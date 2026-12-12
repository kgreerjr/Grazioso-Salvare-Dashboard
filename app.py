# ============================================================================
# Name        : app.py
# Author      : Kenneth Greer Jr
# Date        : 11/28/2026
# Version     : 2.0
# Description : Starts the Grazioso Salvare dashboard as a standalone web app.
#               Version 1.0 only ran inside JupyterLab with jupyter_dash and
#               debug=True. Run this with "python app.py" after manage.py setup
# ============================================================================

import logging
import os
import sys

from grazioso.animal_shelter import AnimalShelter, DatabaseError
from grazioso.auth import UserStore
from grazioso.config import ConfigError, load_settings
from grazioso.dashboard import DashboardService, create_dashboard
from grazioso.web import create_server

HERE = os.path.dirname(os.path.abspath(__file__))


def build_app(settings):
    shelter = AnimalShelter(settings.mongo_uri, settings.db_name, settings.collection)
    user_store = UserStore(shelter.database["app_users"])
    server = create_server(settings, user_store)
    service = DashboardService(shelter, user_store)
    return create_dashboard(server, service, os.path.join(HERE, "assets"))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_settings()
        app = build_app(settings)
    except (ConfigError, DatabaseError) as e:
        # a clear one line message instead of a stack trace
        print("Could not start the dashboard: %s" % e, file=sys.stderr)
        sys.exit(1)

    print("Dashboard running at http://%s:%d" % (settings.host, settings.port))
    app.run(host=settings.host, port=settings.port, debug=settings.debug)


if __name__ == "__main__":
    main()
