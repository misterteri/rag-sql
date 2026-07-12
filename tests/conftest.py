import pytest

from data.generate_db import generate


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    p = tmp_path_factory.mktemp("db") / "db.sqlite"
    generate(str(p))
    return str(p)
