"""The office source for a real server process: the form's address comes from the environment."""

import os

from source import Office

OFFICE = Office()
OFFICE.url = os.environ.get("ORBERAD_TEST_FORM", "")
