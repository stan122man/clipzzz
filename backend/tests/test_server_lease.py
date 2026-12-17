import pytest
from backend.app.server_lease import library_server_lease


def test_one_server_per_database_with_release_on_failure(tmp_path):
    db=tmp_path/'library.db'
    with pytest.raises(ValueError):
        with library_server_lease(db):
            with pytest.raises(RuntimeError, match='already has a running server'):
                with library_server_lease(db): pass
            with library_server_lease(tmp_path/'separate-lab.db'): pass
            raise ValueError('simulated crash')
    with library_server_lease(db): pass
