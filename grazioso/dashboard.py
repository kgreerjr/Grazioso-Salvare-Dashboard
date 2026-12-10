# ============================================================================
# Name        : dashboard.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : The Grazioso Salvare dashboard, moved out of the Jupyter
#               notebook (jupyter_dash is deprecated) into a normal Dash app.
#               Version 1.0 loaded all 10,000 records into pandas at startup and
#               did the filtering, paging and breed counts in Python. Now the
#               table asks MongoDB for one page at a time with a projection, the
#               pie chart is a $match/$group pipeline, and the map reads fields by
#               name instead of by column position. DashboardService holds the
#               logic so it can be tested without a browser, the callbacks just
#               pass values in and out of it
# ============================================================================

import logging
import math

import dash_leaflet as dl
import flask
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, dash_table, dcc, html, no_update

from . import queries
from .animal_shelter import DatabaseError
from .records import ANIMAL_TYPES, OUTCOME_TYPES, SEXES, build_new_record
from .web import csrf_token

log = logging.getLogger(__name__)

PAGE_SIZE = 10

# Austin TX is at [30.75,-97.48]
AUSTIN = [30.75, -97.48]

FILTER_OPTIONS = [
    {"label": "Water Rescue", "value": "water"},
    {"label": "Mountain or Wilderness Rescue", "value": "mountain"},
    {"label": "Disaster or Individual Tracking", "value": "disaster"},
    {"label": "Reset", "value": "reset"},
]

COLUMNS = [{"name": field, "id": field, "deletable": False, "selectable": True,
            "type": "numeric" if field in queries.NUMERIC_FIELDS else "text"}
           for field in queries.TABLE_FIELDS]

# shown to the user when the database is down, the real error only goes to the log
DB_DOWN = "The database could not be reached. Please try again in a minute."


class DashboardService(object):

    def __init__(self, shelter, user_store):
        self.shelter = shelter
        self.user_store = user_store

    def _match(self, filter_type, filter_query):
        return queries.combine(queries.rescue_query(filter_type),
                               queries.parse_table_filter(filter_query))

    def table_page(self, filter_type, page, page_size, sort_by, filter_query):
        # returns (rows, page_count, message) for one page of the table
        try:
            match = self._match(filter_type, filter_query)
        except ValueError as e:
            return [], 1, str(e)

        page_size = min(max(1, int(page_size or PAGE_SIZE)), 100)
        try:
            total = self.shelter.count(match)
            page_count = max(1, math.ceil(total / page_size))
            # a page past the end (after the filter changed) drops back to the last page
            page = min(max(0, int(page or 0)), page_count - 1)
            rows = self.shelter.read(match, queries.TABLE_PROJECTION,
                                     skip=page * page_size, limit=page_size,
                                     sort=queries.table_sort(sort_by))
        except DatabaseError:
            return [], 1, DB_DOWN

        noun = "animals" if filter_type == "reset" else "dogs"
        return rows, page_count, "%s %s match" % ("{:,}".format(total), noun)

    def breed_counts(self, filter_type, filter_query):
        # returns (breed counts, message) for the pie chart
        try:
            match = self._match(filter_type, filter_query)
        except ValueError as e:
            return [], str(e)
        try:
            return self.shelter.aggregate(queries.breed_pie_pipeline(match)), ""
        except DatabaseError:
            return [], DB_DOWN

    def _is_staff(self, username):
        # checked against the database on every write, hiding the staff panel
        # from viewers is only for looks, this is the real check
        if not username:
            return False
        try:
            return self.user_store.get_role(username) == "staff"
        except Exception:
            return False

    def add_record(self, username, form):
        # returns a message for the staff panel and True if a record was saved
        if not self._is_staff(username):
            log.warning("blocked add_record from %s", username)
            return "Only staff can add records.", False
        record, errors = build_new_record(form, 0)
        if errors:
            return " ".join(errors), False
        try:
            record["rec_num"] = self.shelter.next_record_number()
            self.shelter.create(record)
            self.shelter.audit(username, "create", record["rec_num"])
        except DatabaseError:
            return "The record could not be saved.", False
        return "Saved record %d for %s." % (record["rec_num"], record["animal_id"]), True

    def update_outcome(self, username, rec_num, outcome):
        if not self._is_staff(username):
            log.warning("blocked update_outcome from %s", username)
            return "Only staff can change outcomes.", False
        if outcome not in OUTCOME_TYPES:
            return "Pick an outcome from the list.", False
        # the record number has to be a real whole number, never a dict like {"$gt": 0}
        if isinstance(rec_num, bool) or not isinstance(rec_num, (int, float)) \
                or rec_num != int(rec_num) or rec_num < 0:
            return "Select a row in the table first.", False
        rec_num = int(rec_num)
        try:
            changed = self.shelter.update({"rec_num": rec_num},
                                          {"$set": {"outcome_type": outcome}})
            if changed:
                self.shelter.audit(username, "update outcome_type=%s" % outcome, rec_num)
        except DatabaseError:
            return "The outcome could not be updated.", False
        if not changed:
            return "Record %d already has that outcome." % rec_num, False
        return "Record %d outcome changed to %s." % (rec_num, outcome), True


def _staff_panel():
    dropdown = lambda id_, options: dcc.Dropdown(id=id_, options=options, clearable=False)
    field = lambda label, control: html.Div([html.Label(label), control],
                                            style={"flex": "1 1 180px", "margin": "4px"})
    return html.Div(id="staff-panel", children=[
        html.H3("Staff Tools"),
        html.P("Add a new outcome record. Every field is checked here and again by the database."),
        html.Div(style={"display": "flex", "flexWrap": "wrap"}, children=[
            field("Animal ID", dcc.Input(id="new-animal-id", maxLength=7, placeholder="A123456")),
            field("Name", dcc.Input(id="new-name", maxLength=50)),
            field("Animal type", dropdown("new-animal-type", ANIMAL_TYPES)),
            field("Breed", dcc.Input(id="new-breed", maxLength=100)),
            field("Color", dcc.Input(id="new-color", maxLength=50)),
            field("Sex", dropdown("new-sex", SEXES)),
            field("Age in weeks", dcc.Input(id="new-age", type="number", min=0, max=1560)),
            field("Outcome", dropdown("new-outcome", OUTCOME_TYPES)),
            field("Latitude", dcc.Input(id="new-lat", type="number", value=AUSTIN[0])),
            field("Longitude", dcc.Input(id="new-long", type="number", value=AUSTIN[1])),
        ]),
        html.Button("Save Record", id="add-button", n_clicks=0),
        html.Div(id="add-status", role="status", style={"margin": "8px 0"}),
        html.Hr(),
        html.P("Change the outcome of the row selected in the table."),
        html.Div(style={"display": "flex", "gap": "8px", "alignItems": "center"}, children=[
            html.Div(dropdown("edit-outcome", OUTCOME_TYPES), style={"width": "240px"}),
            html.Button("Update Outcome", id="update-button", n_clicks=0),
        ]),
        html.Div(id="update-status", role="status", style={"margin": "8px 0"}),
    ])


def build_layout(logo_url):
    # dash calls this on every page load, so the signed in user and role come
    # from that request's session
    signed_in = flask.has_request_context() and flask.session.get("username")
    if not signed_in:
        return html.Div("Please sign in.")
    username = flask.session.get("username")
    role = flask.session.get("role", "viewer")

    return html.Div([
        # keeps a count of saves so the table and chart reload after a staff change
        dcc.Store(id="data-version", data=0),

        html.Div(style={"textAlign": "right"}, children=[
            html.Span("Signed in as %s (%s) " % (username, role)),
            html.Form(action="/logout", method="POST", style={"display": "inline"}, children=[
                dcc.Input(type="hidden", name="csrf_token", value=csrf_token()),
                html.Button("Sign out", type="submit"),
            ]),
        ]),

        html.Center(html.B(html.H1("SNHU CS-340 Dashboard"))),

        # the client asked for the logo to be an anchor tag back to their home page,
        # noopener so the new tab can't reach back into this one
        html.Center(html.A(
            html.Img(src=logo_url, alt="Grazioso Salvare logo", style={"height": "250px"}),
            href="https://www.snhu.edu", target="_blank", rel="noopener noreferrer")),

        # unique identifier so this dashboard is clearly mine
        html.Center(html.H3("Kenneth Greer Jr")),
        html.Hr(),

        # radio items because the client picks one rescue type at a time
        html.Center([
            html.B("Filter by Rescue Type"),
            dcc.RadioItems(id="filter-type", options=FILTER_OPTIONS, value="reset", inline=True,
                           labelStyle={"display": "inline-block", "padding": "10px"}),
        ]),
        html.Div(id="table-status", role="status",
                 style={"textAlign": "center", "fontWeight": "bold", "margin": "8px"}),
        html.Hr(),

        dash_table.DataTable(
            id="datatable-id",
            columns=COLUMNS,
            data=[],
            editable=False,
            row_deletable=False,
            # custom means dash sends the page, sort and filter to the server
            # and MongoDB does the work, instead of the browser holding every row
            page_action="custom", page_current=0, page_size=PAGE_SIZE, page_count=1,
            sort_action="custom", sort_mode="multi", sort_by=[],
            filter_action="custom", filter_query="",
            filter_options={"case": "insensitive"},
            column_selectable="multi", selected_columns=[],
            row_selectable="single", selected_rows=[0],
            style_table={"overflowX": "auto"},
            style_header={"fontWeight": "bold", "backgroundColor": "#E8E8E8"},
            style_cell={"textAlign": "left", "minWidth": "100px", "width": "140px",
                        "maxWidth": "200px", "overflow": "hidden",
                        "textOverflow": "ellipsis"},
        ),
        html.Br(),
        html.Hr(),

        # pie chart and the map side by side
        html.Div(className="row", style={"display": "flex", "flexWrap": "wrap"}, children=[
            html.Div(id="graph-id", className="col s12 m6", style={"flex": "1 1 480px"}),
            html.Div(id="map-id", className="col s12 m6", style={"flex": "1 1 480px"}),
        ]),

        # only staff get the tools on their page, the server checks the role again anyway
        _staff_panel() if role == "staff" else html.Div(),
    ], style={"padding": "0 16px"})


def create_dashboard(server, service, assets_folder):
    app = Dash(__name__, server=server, url_base_pathname="/",
               assets_folder=assets_folder, title="Grazioso Salvare Dashboard",
               # the staff panel isn't in a viewer's layout, so its callbacks
               # have nothing to attach to for them
               suppress_callback_exceptions=True)
    logo_url = app.get_asset_url("grazioso_salvare_logo.png")
    app.layout = lambda: build_layout(logo_url)

    # one page of the table, every input that changes what's shown is here
    @app.callback([Output("datatable-id", "data"),
                   Output("datatable-id", "page_count"),
                   Output("table-status", "children")],
                  [Input("filter-type", "value"),
                   Input("datatable-id", "page_current"),
                   Input("datatable-id", "page_size"),
                   Input("datatable-id", "sort_by"),
                   Input("datatable-id", "filter_query"),
                   Input("data-version", "data")])
    def update_dashboard(filter_type, page, page_size, sort_by, filter_query, _version):
        return service.table_page(filter_type, page, page_size, sort_by, filter_query)

    # back to the first page and the top row whenever the filter changes
    @app.callback([Output("datatable-id", "page_current"),
                   Output("datatable-id", "selected_rows")],
                  [Input("filter-type", "value"),
                   Input("datatable-id", "filter_query")])
    def reset_table_view(_filter_type, _filter_query):
        return 0, [0]

    # breeds of animal by how many match the current filters
    @app.callback(Output("graph-id", "children"),
                  [Input("filter-type", "value"),
                   Input("datatable-id", "filter_query"),
                   Input("data-version", "data")])
    def update_graphs(filter_type, filter_query, _version):
        counts, message = service.breed_counts(filter_type, filter_query)
        if message:
            return [html.H4(message)]
        if not counts:
            return [html.H4("No animals match this rescue type")]
        # graph_objects instead of plotly express, so pandas isn't needed at all anymore
        figure = go.Figure(go.Pie(labels=[c["_id"] for c in counts],
                                  values=[c["count"] for c in counts]))
        figure.update_layout(title="Preferred Animals by Breed")
        return [dcc.Graph(figure=figure)]

    # highlight the columns the user selects
    @app.callback(Output("datatable-id", "style_data_conditional"),
                  [Input("datatable-id", "selected_columns")])
    def update_styles(selected_columns):
        return [{"if": {"column_id": i}, "background_color": "#D2F3FF"}
                for i in (selected_columns or [])]

    # map pin for the selected row, fields are read by name now, version 1.0
    # used iloc[row, 13] and broke if the column order ever changed
    @app.callback(Output("map-id", "children"),
                  [Input("datatable-id", "data"),
                   Input("datatable-id", "selected_rows")])
    def update_map(rows, selected):
        if not rows:
            return [html.H4("No location to show")]
        row = selected[0] if selected else 0
        if row >= len(rows):
            row = 0
        animal = rows[row]
        lat = animal.get("location_lat")
        lon = animal.get("location_long")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            lat, lon = AUSTIN
        return [dl.Map(style={"width": "100%", "height": "500px"}, center=AUSTIN, zoom=10,
                       children=[dl.TileLayer(id="base-layer-id"),
                                 dl.Marker(position=[lat, lon], children=[
                                     dl.Tooltip(str(animal.get("breed", ""))),
                                     dl.Popup([html.H1("Animal Name"),
                                               html.P(str(animal.get("name") or "No name"))]),
                                 ])])]

    # staff - save a new record
    @app.callback([Output("add-status", "children"),
                   Output("data-version", "data", allow_duplicate=True)],
                  Input("add-button", "n_clicks"),
                  [State("new-animal-id", "value"), State("new-name", "value"),
                   State("new-animal-type", "value"), State("new-breed", "value"),
                   State("new-color", "value"), State("new-sex", "value"),
                   State("new-age", "value"), State("new-outcome", "value"),
                   State("new-lat", "value"), State("new-long", "value"),
                   State("data-version", "data")],
                  prevent_initial_call=True)
    def save_record(_clicks, animal_id, name, animal_type, breed, color, sex, age,
                    outcome, lat, lon, version):
        form = {"animal_id": animal_id, "name": name, "animal_type": animal_type,
                "breed": breed, "color": color, "sex_upon_outcome": sex,
                "age_upon_outcome_in_weeks": age, "outcome_type": outcome,
                "location_lat": lat, "location_long": lon}
        message, saved = service.add_record(flask.session.get("username"), form)
        return message, (version or 0) + 1 if saved else no_update

    # staff - change the outcome of the selected row
    @app.callback([Output("update-status", "children"),
                   Output("data-version", "data", allow_duplicate=True)],
                  Input("update-button", "n_clicks"),
                  [State("datatable-id", "data"), State("datatable-id", "selected_rows"),
                   State("edit-outcome", "value"), State("data-version", "data")],
                  prevent_initial_call=True)
    def change_outcome(_clicks, rows, selected, outcome, version):
        if not rows or not selected or selected[0] >= len(rows):
            return "Select a row in the table first.", no_update
        rec_num = rows[selected[0]].get("rec_num")
        message, saved = service.update_outcome(flask.session.get("username"), rec_num, outcome)
        return message, (version or 0) + 1 if saved else no_update

    return app
