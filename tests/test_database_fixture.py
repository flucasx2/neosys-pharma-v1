"""Minimal target identity guard for the isolated P9 PostgreSQL suite."""

import re


def validate_p9_target(url: str, environment):
    """Accept only the specifically identified disposable P9 test database."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    run_id = environment.get("P9_TEST_RUN_ID", "")
    database = environment.get("P9_TEST_DATABASE", "")
    project = environment.get("P9_TEST_PROJECT", "")
    parsed = make_url(url)
    expected_database = "neosys_p9_test_" + run_id
    if (
        environment.get("P9_TEST_DISPOSABLE") != "1"
        or not re.fullmatch(r"p9dev01_[a-f0-9]{8}", run_id)
        or database != expected_database
        or project != "neosys-p9-dev-01-" + run_id
        or parsed.get_backend_name() != "postgresql"
        or parsed.host not in {"p9-test-db", "localhost", "127.0.0.1"}
        or parsed.port != 5432
        or parsed.username != "neosys_p9_test"
        or parsed.database != database
        or environment.get("DATABASE_URL") != url
        or environment.get("P9_TEST_DATABASE_URL") != url
    ):
        raise RuntimeError("Identité de campagne PostgreSQL P9 jetable absente ou incohérente.")
    for key, value in environment.items():
        if value and (key.endswith("URL") or key.endswith("_URL")):
            if key in {"DATABASE_URL", "P9_TEST_DATABASE_URL"} and value == url:
                continue
            if key.startswith("TEST_"):
                other = make_url(value)
                if other.get_backend_name() == "postgresql" and other.host in {"localhost", "127.0.0.1"}:
                    continue
            if key == "TEST_DATABASE_URL" and value == url:
                continue
            else:
                raise RuntimeError("URL héritée ou ambiguë; cible P9 refusée.")

    engine = create_engine(url, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            identity = connection.execute(text(
                "SELECT current_database(), current_user, inet_server_port(), "
                "(SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                "WHERE datname=current_database()), "
                "(SELECT pg_get_userbyid(datdba) FROM pg_database "
                "WHERE datname=current_database())"
            )).one()
        expected = (
            database, "neosys_p9_test", 5432,
            "NeoSys P9 disposable test database", "neosys_p9_test",
        )
        if identity != expected:
            raise RuntimeError("Marqueur ou propriétaire de campagne P9 inattendu.")
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("Prévol d’identité P9 échoué; cible refusée.") from None
    finally:
        engine.dispose()
    return "p9"
