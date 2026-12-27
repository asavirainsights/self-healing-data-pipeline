import json

import pytest

from selfheal.ingestion import IngestionError, parse_csv, read_batch


def read(path, config, tmp_path):
    return read_batch(path, config.contract, tmp_path / "raw", 200)


def test_csv_is_parsed_and_raw_bytes_are_preserved(clean, deliver, config, tmp_path):
    path = deliver(clean)
    batch = read(path, config, tmp_path)
    assert batch.received_records == 200 and not batch.corrupt_rows
    assert batch.frame["amount"].tolist() == clean["amount"].tolist()
    assert open(batch.raw_path, "rb").read() == path.read_bytes()


def test_jsonl_and_json_array_give_the_same_frame(clean, deliver, config, tmp_path):
    lines = read(deliver(clean, "a.jsonl"), config, tmp_path)
    records = clean.astype(object).where(clean.notna(), None).to_dict("records")
    array = read(deliver(json.dumps(records), "b.json"), config, tmp_path)
    assert lines.frame.equals(array.frame)


def test_batch_id_depends_on_content_only(clean, deliver, config, tmp_path):
    a = read(deliver(clean, "a.csv"), config, tmp_path)
    b = read(deliver(clean, "b.csv"), config, tmp_path)
    c = read(deliver(clean.iloc[1:], "c.csv"), config, tmp_path)
    assert a.batch_id == b.batch_id != c.batch_id


def test_damaged_lines_do_not_affect_their_neighbours():
    text = 'a,b\n1,2\n"3,4\n5\n6,7,8\n9,\x0010\n"x,y",11\n'
    header, numbers, rows, corrupt, error = parse_csv(text)
    assert error is None and numbers == [1, 6] and rows == [["1", "2"], ["x,y", "11"]]
    assert [c.row_number for c in corrupt] == [2, 3, 4, 5]


@pytest.mark.parametrize("text", ["", "\n\n", "\x00\x01,b\n1,2\n", "a,a\n1,2\n", "a,\n1,2\n", "single\n1\n"])
def test_unusable_csv_headers_are_reported(text):
    assert parse_csv(text)[4] is not None


def test_header_only_file_has_no_records(clean, deliver, config, tmp_path):
    batch = read(deliver(clean.iloc[:0]), config, tmp_path)
    assert batch.received_records == 0 and batch.unreadable_reason is None


def test_bad_json_lines_are_isolated(deliver, config, tmp_path):
    batch = read(deliver('{"a": 1, "b": null}\n{broken\n[1]\n{"a": 2.5}\n', "x.jsonl"), config, tmp_path)
    assert batch.frame["a"].tolist() == ["1", "2.5"]
    assert [c.row_number for c in batch.corrupt_rows] == [2, 3]


def test_truncated_json_array_is_unreadable(deliver, config, tmp_path):
    assert read(deliver('[{"a": 1}, {"a"', "x.json"), config, tmp_path).unreadable_reason


def test_null_tokens_become_null(deliver, config, tmp_path):
    batch = read(deliver("a,b\nNULL,x\n,N/A\n"), config, tmp_path)
    assert batch.frame["a"].isna().all() and batch.frame["b"].isna().tolist() == [False, True]


def test_unsupported_missing_and_oversized_files_are_refused(deliver, config, tmp_path):
    with pytest.raises(IngestionError, match="unsupported"):
        read(deliver("x", "a.xml"), config, tmp_path)
    with pytest.raises(IngestionError, match="not found"):
        read(tmp_path / "none.csv", config, tmp_path)
    with pytest.raises(IngestionError, match="limit"):
        read_batch(deliver("a,b\n1,2\n"), config.contract, tmp_path / "raw", 0.000001)
