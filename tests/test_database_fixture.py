"""Minimal target identity guard for the isolated P9 PostgreSQL suite."""

import re
import pytest


# Only these additional PostgreSQL URLs are permitted beside the dedicated P9
# target. Each one has a fixed database name and a database comment installed
# by the CI disposable-database bootstrap. Do not infer safety from localhost
# alone: a developer's or runner's local persistent database is still unsafe.
_AUXILIARY_TEST_DATABASES = {
    "TEST_DATABASE_URL": (
        "P4P5_CONFIRM_DATABASE", "neosys_p4p5_ci", "NEOSYS_P4P5_DISPOSABLE",
    ),
    "TEST_CONSOLIDATION_MIGRATION_URL": (
        "CONSOLIDATION_CONFIRM_DATABASE", "neosys_consolidation_migrations_ci",
        "NEOSYS_CONSOLIDATION_MIGRATIONS_DISPOSABLE",
    ),
    "TEST_P5CONF1B_DATABASE_URL": (
        "P5CONF1B_CONFIRM_DATABASE", "neosys_p5conf1b_ci",
        "NEOSYS_P5CONF1B_DISPOSABLE_CI",
    ),
    "TEST_P5C2_MIGRATION_URL": (
        "P5C2_CONFIRM_DATABASE", "neosys_p5c2_migrations_ci",
        "NEOSYS_P5C2_DISPOSABLE",
    ),
    "TEST_P5C_MIGRATION_URL": (
        "P5C_CONFIRM_DATABASE", "neosys_p5c_migrations_ci",
        "NEOSYS_P5C_DISPOSABLE",
    ),
    "TEST_MIGRATION_DATABASE_URL": (
        "TEST_MIGRATION_CONFIRM_DATABASE", "neosys_migration",
        "NEOSYS_MIGRATION_DISPOSABLE_CI",
    ),
    "TEST_P405_MIGRATION_DATABASE_URL": (
        "P405_CONFIRM_DATABASE", "neosys_p405_migrations",
        "NEOSYS_P405_MIGRATIONS_DISPOSABLE",
    ),
    "TEST_P4B_MIGRATION_DATABASE_URL": (
        "P4B_CONFIRM_DATABASE", "neosys_p4b_migration",
        "NEOSYS_P4B_MIGRATION_DISPOSABLE_CI",
    ),
    "TEST_P4C_MIGRATION_DATABASE_URL": (
        "P4C_CONFIRM_DATABASE", "neosys_p4c_migration",
        "NEOSYS_P4C_MIGRATION_DISPOSABLE_CI",
    ),
}
_AUXILIARY_IDENTITY_CACHE = set()


def _require_database_identity(identity, expected, message):
    if tuple(identity) != tuple(expected):
        raise RuntimeError(message)
    return True


def _database_url_keys(environment):
    """Yield PostgreSQL URLs, excluding unrelated HTTP runner URLs."""
    from sqlalchemy.engine import make_url

    for key, value in environment.items():
        if not value or not (key.endswith("URL") or key.endswith("_URL")):
            continue
        database_named = (
            key in {"DATABASE_URL", "P9_TEST_DATABASE_URL"}
            or key.endswith("_DATABASE_URL")
            or key.endswith("_MIGRATION_URL")
        )
        try:
            is_postgresql = make_url(value).get_backend_name() == "postgresql"
        except Exception:
            if database_named:
                yield key, value
            continue
        if database_named or is_postgresql:
            yield key, value


def _validate_auxiliary_test_urls(p9_url, environment):
    """Check names, endpoint and explicit disposable identity of coexisting DBs."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    for key, value, database, marker in _validate_auxiliary_url_config(p9_url, environment):
        parsed = make_url(value)
        identity_key = (parsed.host, parsed.port, parsed.username, database, marker)
        if identity_key in _AUXILIARY_IDENTITY_CACHE:
            continue
        engine = create_engine(value, connect_args={"connect_timeout": 5})
        try:
            with engine.connect() as connection:
                identity = connection.execute(text(
                    "SELECT current_database(), current_user, inet_server_port(), "
                    "(SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                    "WHERE datname=current_database()), "
                    "(SELECT pg_get_userbyid(datdba) FROM pg_database "
                    "WHERE datname=current_database())"
                )).one()
            _require_database_identity(
                identity, (database, "neosys_test", 5432, marker, "neosys_test"),
                "Marqueur ou propriétaire d’une base de test P3/P4/P5 inattendu.",
            )
            _AUXILIARY_IDENTITY_CACHE.add(identity_key)
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError("Prévol d’identité d’une base de test P3/P4/P5 échoué.") from None
        finally:
            engine.dispose()


def _validate_auxiliary_url_config(p9_url, environment):
    """Validate only known test DB URL variables; ignore unrelated runner URLs."""
    from sqlalchemy.engine import make_url

    validated = []
    for key, value in _database_url_keys(environment):
        if key in {"DATABASE_URL", "P9_TEST_DATABASE_URL"} and value == p9_url:
            continue
        expected = _AUXILIARY_TEST_DATABASES.get(key)
        if expected is None:
            raise RuntimeError("URL de base non autorisée présente dans l’environnement P9.")
        confirmation_key, database, marker = expected
        parsed = make_url(value)
        if (
            environment.get(confirmation_key) != database
            or parsed.get_backend_name() != "postgresql"
            or parsed.host not in {"localhost", "127.0.0.1"}
            or parsed.port != 5432
            or parsed.username != "neosys_test"
            or parsed.database != database
        ):
            raise RuntimeError("Identité d’une base de test P3/P4/P5 absente ou incohérente.")
        validated.append((key, value, database, marker))
    return validated


def _validate_p9_target_config(url, environment):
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
    return run_id, database, project


def validate_p9_target(url: str, environment):
    """Accept only the specifically identified disposable P9 test database."""
    from sqlalchemy import create_engine, text

    _run_id, database, _project = _validate_p9_target_config(url, environment)
    _validate_auxiliary_test_urls(url, environment)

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
        _require_database_identity(identity, expected, "Marqueur ou propriétaire de campagne P9 inattendu.")
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("Prévol d’identité P9 échoué; cible refusée.") from None
    finally:
        engine.dispose()
    return "p9"


def _p9_test_environment(url):
    run_id = "p9dev01_1234abcd"
    database = "neosys_p9_test_" + run_id
    return {
        "P9_TEST_DISPOSABLE": "1",
        "P9_TEST_RUN_ID": run_id,
        "P9_TEST_DATABASE": database,
        "P9_TEST_PROJECT": "neosys-p9-dev-01-" + run_id,
        "DATABASE_URL": url,
        "P9_TEST_DATABASE_URL": url,
    }


def test_p9_target_configuration_requires_exact_disposable_identity():
    url = "postgresql+psycopg://neosys_p9_test:synthetic@localhost:5432/neosys_p9_test_p9dev01_1234abcd"
    env = _p9_test_environment(url)
    assert _validate_p9_target_config(url, env)[1] == "neosys_p9_test_p9dev01_1234abcd"

    for changed in (
        {"P9_TEST_DISPOSABLE": "0"},
        {"P9_TEST_DATABASE": "neosys_p4p5_ci"},
        {"P9_TEST_PROJECT": "other-project"},
    ):
        with pytest.raises(RuntimeError):
            _validate_p9_target_config(url, {**env, **changed})
    for unsafe_url in (
        url.replace("localhost", "db.example.invalid"),
        url.replace(":5432/", ":5433/"),
        url.replace("neosys_p9_test:", "postgres:"),
    ):
        with pytest.raises(RuntimeError):
            _validate_p9_target_config(unsafe_url, {**env, "DATABASE_URL": unsafe_url, "P9_TEST_DATABASE_URL": unsafe_url})


def test_p9_target_refuses_wrong_database_marker_or_owner():
    expected = (
        "neosys_p9_test_p9dev01_1234abcd", "neosys_p9_test", 5432,
        "NeoSys P9 disposable test database", "neosys_p9_test",
    )
    assert _require_database_identity(expected, expected, "unexpected")
    for index, value in ((0, "neosys_p4p5_ci"), (1, "neosys_test"), (2, 5433),
                         (3, "not-disposable"), (4, "postgres")):
        actual = list(expected)
        actual[index] = value
        with pytest.raises(RuntimeError, match="cible refusée"):
            _require_database_identity(actual, expected, "cible refusée")


def test_p9_target_allows_only_identity_checked_auxiliary_test_urls():
    p9_url = "postgresql+psycopg://neosys_p9_test:synthetic@localhost:5432/neosys_p9_test_p9dev01_1234abcd"
    env = _p9_test_environment(p9_url)
    env["GITHUB_SERVER_URL"] = "https://github.com"
    for key, (confirmation, database, _marker) in _AUXILIARY_TEST_DATABASES.items():
        env[key] = f"postgresql+psycopg://neosys_test:synthetic@localhost:5432/{database}"
        env[confirmation] = database
    validated = _validate_auxiliary_url_config(p9_url, env)
    assert len(validated) == len(_AUXILIARY_TEST_DATABASES)
    assert {item[0] for item in validated} == set(_AUXILIARY_TEST_DATABASES)

    # A local endpoint without the exact test database identity is still unsafe.
    env["OTHER_DATABASE_URL"] = "postgresql+psycopg://neosys_test:synthetic@localhost:5432/customer_data"
    with pytest.raises(RuntimeError, match="URL de base non autorisée"):
        _validate_auxiliary_url_config(p9_url, env)

    del env["OTHER_DATABASE_URL"]
    env["POSTGRES_SERVICE_URL"] = "postgresql://admin:synthetic@localhost:5432/postgres"
    with pytest.raises(RuntimeError, match="URL de base non autorisée"):
        _validate_auxiliary_url_config(p9_url, env)

    del env["POSTGRES_SERVICE_URL"]
    invalid_overrides = (
        {"TEST_DATABASE_URL": "postgresql+psycopg://neosys_test:synthetic@db.example.invalid:5432/neosys_p4p5_ci"},
        {"TEST_DATABASE_URL": "postgresql+psycopg://neosys_test:synthetic@localhost:5433/neosys_p4p5_ci"},
        {"TEST_DATABASE_URL": "postgresql+psycopg://postgres:synthetic@localhost:5432/neosys_p4p5_ci"},
        {"P4P5_CONFIRM_DATABASE": "customer_data"},
    )
    for changed in invalid_overrides:
        with pytest.raises(RuntimeError, match="Identité d’une base"):
            _validate_auxiliary_url_config(p9_url, {**env, **changed})
