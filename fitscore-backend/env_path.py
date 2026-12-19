"""Load the one project .env file.

The file is at the project root:
  <project>/.env

All Python modules call load_env() instead of load_dotenv().
Real environment values win over the file.
"""

from pathlib import Path

from dotenv import load_dotenv

ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"


def load_env():
    """Read the project .env file."""
    load_dotenv(ROOT_ENV)
