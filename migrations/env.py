from neosys_pharma.infrastructure import facturation_organisme_models
from neosys_pharma.infrastructure import creance_models
from neosys_pharma.infrastructure import caisse_models, regularisation_models, client_models, tiers_payants_models, prise_en_charge_models
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
from neosys_pharma.infrastructure.config import require_database_url
from neosys_pharma.infrastructure.database import Base
from neosys_pharma.infrastructure import organisation_models  # registers ORM metadata
from neosys_pharma.infrastructure import securite_models
from neosys_pharma.infrastructure import authentification_models
from neosys_pharma.infrastructure import catalogue_models
from neosys_pharma.infrastructure import catalogue_qualification_models
from neosys_pharma.infrastructure import promotion_models, package_models
from neosys_pharma.infrastructure import fournisseurs_models, reapprovisionnement_models, commandes_fournisseur_models
from neosys_pharma.infrastructure import reception_models
from neosys_pharma.infrastructure import reception_draft_models

from neosys_pharma.infrastructure import tarification_models, import_catalogue_models
from neosys_pharma.infrastructure import monnaie_models

from neosys_pharma.infrastructure import stock_models, vente_models, proforma_models
from neosys_pharma.infrastructure import acquisition_cost_models
from neosys_pharma.infrastructure.acquisition_cost_models import AffectationCoucheMouvementModel
from neosys_pharma.infrastructure import import_dossier_models
from neosys_pharma.infrastructure import import_expedition_models
from neosys_pharma.infrastructure import import_paiement_models
from neosys_pharma.infrastructure import import_frais_models
from neosys_pharma.infrastructure import approvisionnement_models
from neosys_pharma.infrastructure import facture_fournisseur_models
from neosys_pharma.infrastructure import import_rapprochement_facture_models
from neosys_pharma.infrastructure import retours_fournisseur_models

target_metadata = Base.metadata

config.set_main_option("sqlalchemy.url", require_database_url().replace("%", "%%"))

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=True
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
