"""Dashboard entry point. Start it with: python -m selfheal dashboard"""

import streamlit as st

from selfheal.dashboard import pages, ui

st.set_page_config(page_title="Self-healing pipeline", page_icon="🩺", layout="wide")
st.markdown(ui.CSS, unsafe_allow_html=True)

PAGES = [
    st.Page(pages.overview, title="Overview", icon=":material/dashboard:", default=True),
    st.Page(pages.monitoring, title="Pipeline monitoring", icon=":material/monitoring:"),
    st.Page(pages.quality, title="Data quality", icon=":material/fact_check:"),
    st.Page(pages.incident_page, title="Incidents", icon=":material/report:", url_path="incidents"),
    st.Page(pages.recovery, title="Recovery analytics", icon=":material/healing:"),
    st.Page(pages.experiments, title="Experiment results", icon=":material/science:"),
    st.Page(pages.simulation, title="Failure simulation", icon=":material/bolt:"),
]
current = st.navigation(PAGES, position="hidden")
ui.top_bar(PAGES, current)
current.run()
