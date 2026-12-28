import logging

from peewee import (
    BooleanField,
    CharField,
    DateField,
    DateTimeField,
    DecimalField,
    FloatField,
    ForeignKeyField,
    IntegerField,
    MySQLDatabase,
    SqliteDatabase,
    TextField,
)
from playhouse.migrate import SqliteMigrator, migrate

from app.models import AGENT_MODELS, ALL_MODELS, SYNC_MODELS


logger = logging.getLogger(__name__)


class SchemaValidationError(RuntimeError):
    """Raised when a workstation finds an incomplete runtime schema."""


class SchemaTooNewError(SchemaValidationError):
    """La base compartida tiene un esquema mas nuevo que el de esta aplicacion.

    Ocurre cuando otro puesto, con una version mas nueva, migro la base al abrir
    (`FEMAG_AUTO_MIGRATE_SCHEMA`). No falta nada en la base: al puesto le falta la
    aplicacion nueva, y la accion correcta es actualizar, no preparar el esquema.
    """


def _is_mysql_database(database) -> bool:
    """Recognize Peewee MySQL databases and lightweight test doubles."""
    return isinstance(database, MySQLDatabase) or database.__class__.__name__ == "MySQLDatabase"


def _is_sqlite_database(database) -> bool:
    """Recognize Peewee SQLite databases and lightweight test doubles."""
    return isinstance(database, SqliteDatabase) or database.__class__.__name__ == "SqliteDatabase"


def validate_runtime_schema(database) -> None:
    """Validate required tables and columns without changing the database."""
    existing_tables, columns_by_table, indexes_by_table = _runtime_schema_snapshot(
        database
    )
    required_tables = {model._meta.table_name for model in ALL_MODELS}
    missing_tables = sorted(required_tables - existing_tables)
    if missing_tables:
        raise SchemaValidationError(
            "Faltan tablas requeridas: " + ", ".join(missing_tables)
        )

    missing_columns = []
    for model in ALL_MODELS:
        table_name = model._meta.table_name
        existing_columns = columns_by_table.get(table_name, set())
        required_columns = {field.column_name for field in model._meta.sorted_fields}
        missing = sorted(required_columns - existing_columns)
        if missing:
            missing_columns.append(f"{table_name}: {', '.join(missing)}")

    if missing_columns:
        raise SchemaValidationError(
            "Faltan columnas requeridas (" + "; ".join(missing_columns) + ")"
        )

    missing_indexes = []
    newer_indexes = []
    for model in ALL_MODELS:
        table_name = model._meta.table_name
        # SQLite expone los indices internos (autoincrementos) con la columna en
        # None. No son indices declarados por el modelo y no sirven para comparar.
        existing_indexes = [
            (index_columns, index_unique)
            for index_columns, index_unique in indexes_by_table.get(table_name, [])
            if all(isinstance(column, str) for column in index_columns)
        ]
        for field_names, unique in model._meta.indexes:
            expected_columns = {
                model._meta.fields[field_name].column_name for field_name in field_names
            }
            compatible = [
                (index_columns, index_unique)
                for index_columns, index_unique in existing_indexes
                if expected_columns <= index_columns and (not unique or index_unique)
            ]
            if any(
                index_columns == expected_columns and (not unique or index_unique)
                for index_columns, index_unique in existing_indexes
            ):
                continue
            detail = f"{table_name}: {', '.join(sorted(expected_columns))}"
            if compatible:
                # La base tiene este indice con columnas EXTRA: es una version mas
                # nueva escrita por otro build. No falta nada, la app esta atrasada.
                index_columns, _index_unique = max(
                    compatible, key=lambda item: len(item[0])
                )
                newer_indexes.append(
                    f"{detail} (la base tiene ademas "
                    f"{', '.join(sorted(index_columns))})"
                )
            else:
                missing_indexes.append(detail)

    if newer_indexes:
        raise SchemaTooNewError(
            "La base de datos tiene una version del esquema mas nueva que esta "
            "aplicacion: " + "; ".join(newer_indexes)
        )

    if missing_indexes:
        raise SchemaValidationError(
            "Faltan indices requeridos (" + "; ".join(missing_indexes) + ")"
        )


def ensure_sync_schema(database) -> None:
    """Crea solo las tablas de sync, sin tocar las tablas de negocio."""
    database.create_tables(SYNC_MODELS, safe=True)
    for model in SYNC_MODELS:
        _ensure_model_columns(database, model)


def ensure_agent_schema(database) -> None:
    """Crea solo las tablas del agente/IA, sin tocar el resto del esquema."""
    existing_tables = (
        set(database.get_tables()) if hasattr(database, "get_tables") else set()
    )
    database.create_tables(AGENT_MODELS, safe=True)
    for model in AGENT_MODELS:
        # Las tablas recién creadas ya traen todas las columnas; las que ya
        # existían pueden venir de una versión anterior y se completan.
        if model._meta.table_name in existing_tables:
            _ensure_model_columns(database, model)


def validate_sync_schema(database) -> None:
    """Valida solo las tablas de sync, sin bloquear puestos de escritorio."""
    missing = [
        model._meta.table_name
        for model in SYNC_MODELS
        if not database.table_exists(model._meta.table_name)
    ]
    if missing:
        raise SchemaValidationError(
            "Faltan tablas de sincronizacion: " + ", ".join(sorted(missing))
        )


def _runtime_schema_snapshot(database):
    if _is_mysql_database(database):
        return _mysql_schema_snapshot(database)

    tables = set(database.get_tables())
    columns = {
        table_name: {column.name for column in database.get_columns(table_name)}
        for table_name in tables
    }
    indexes = {
        table_name: [
            (set(index.columns), index.unique)
            for index in database.get_indexes(table_name)
        ]
        for table_name in tables
    }
    return tables, columns, indexes


def _mysql_schema_snapshot(database):
    table_rows = database.execute_sql(
        "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES "
        "WHERE TABLE_SCHEMA = DATABASE()"
    ).fetchall()
    column_rows = database.execute_sql(
        "SELECT TABLE_NAME, COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
        "WHERE TABLE_SCHEMA = DATABASE()"
    ).fetchall()
    index_rows = database.execute_sql(
        "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, COLUMN_NAME "
        "FROM INFORMATION_SCHEMA.STATISTICS WHERE TABLE_SCHEMA = DATABASE() "
        "ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX"
    ).fetchall()

    tables = {row[0] for row in table_rows}
    columns = {table_name: set() for table_name in tables}
    for table_name, column_name in column_rows:
        columns.setdefault(table_name, set()).add(column_name)

    grouped_indexes = {}
    for table_name, index_name, non_unique, column_name in index_rows:
        key = (table_name, index_name)
        grouped_indexes.setdefault(key, (set(), not bool(non_unique)))[0].add(
            column_name
        )

    indexes = {table_name: [] for table_name in tables}
    for (table_name, _index_name), index_data in grouped_indexes.items():
        indexes.setdefault(table_name, []).append(index_data)
    return tables, columns, indexes


def ensure_runtime_schema(database) -> None:
    database.create_tables(ALL_MODELS, safe=True)
    for model in ALL_MODELS:
        _ensure_model_columns(database, model)
    ensure_sync_schema(database)
    ensure_agent_schema(database)
    _drop_legacy_production_kilos(database)
    if hasattr(database, "atomic"):
        _backfill_client_emails(database)
        _backfill_product_classification(database)
        _backfill_allocation_lote(database)
        _normalize_legacy_pallet_rows(database)
        _consolidate_shared_client_addresses(database)
        _repair_payment_movement_amounts(database)
        _backfill_audit_user_ids(database)
        _backfill_budget_delivery_address(database)
    if hasattr(database, "get_indexes"):
        _ensure_pallet_sequence_index(database)
        _ensure_account_movement_source_index(database)
        _ensure_client_salesperson_index(database)
        _ensure_load_order_destination_salesperson_index(database)
        _ensure_budget_salesperson_index(database)
        _ensure_client_payment_idempotency_index(database)
        _ensure_budget_timing_index(database)
        _ensure_return_line_timing_index(database)
        _ensure_audit_user_index(database)
    _ensure_sqlite_index_integrity(database)


def _backfill_audit_user_ids(database) -> None:
    """Asocia los eventos históricos con la identidad estable del usuario.

    El nombre original se conserva en `AuditLog.user`; sólo se completa la
    referencia `user_id` para los alias que se pueden resolver con seguridad.
    """
    from app.services.audit_identity_service import backfill_audit_user_ids

    with database.atomic():
        backfill_audit_user_ids()


def _line_for_content(order_id: int, destination_id: int, product_id: int):
    from app.models.load_orders import LoadOrderProduct

    line = (
        LoadOrderProduct.select()
        .where(
            (LoadOrderProduct.order == order_id)
            & (LoadOrderProduct.destination == destination_id)
            & (LoadOrderProduct.product == product_id)
        )
        .order_by(LoadOrderProduct.id)
        .first()
    )
    if line is not None:
        return line
    return (
        LoadOrderProduct.select()
        .where(
            (LoadOrderProduct.order == order_id)
            & (LoadOrderProduct.destination.is_null(True))
            & (LoadOrderProduct.product == product_id)
        )
        .order_by(LoadOrderProduct.id)
        .first()
    )


def _backfill_allocation_lote(database) -> None:
    """Copia el lote/fecha del renglon a los contenidos que aun no lo tienen.

    El modelo viejo guardaba un unico lote/fecha en el renglon. Al pasar a
    contenidos por pallet, se conserva ese dato en cada allocation existente.
    """
    from app.models.load_orders import (
        LoadOrderLooseAllocation,
        LoadOrderPalletAllocation,
    )

    null_lote = LoadOrderPalletAllocation.lote.is_null(True)
    null_date = LoadOrderPalletAllocation.fecha_elaboracion.is_null(True)
    null_packaging = LoadOrderPalletAllocation.fecha_envasado.is_null(True)
    with database.atomic():
        for allocation in LoadOrderPalletAllocation.select().where(
            null_lote | null_date | null_packaging
        ):
            line = _line_for_content(
                allocation.pallet.order_id,
                allocation.destination_id,
                allocation.product_id,
            )
            if line is None:
                continue
            changed = False
            if allocation.lote is None and line.lote:
                allocation.lote = line.lote
                changed = True
            if allocation.fecha_elaboracion is None and line.fecha_elaboracion:
                allocation.fecha_elaboracion = line.fecha_elaboracion
                changed = True
            if allocation.fecha_envasado is None and line.fecha_envasado:
                allocation.fecha_envasado = line.fecha_envasado
                changed = True
            if changed:
                allocation.save(
                    only=[
                        LoadOrderPalletAllocation.lote,
                        LoadOrderPalletAllocation.fecha_elaboracion,
                        LoadOrderPalletAllocation.fecha_envasado,
                    ]
                )

        loose_null_lote = LoadOrderLooseAllocation.lote.is_null(True)
        loose_null_date = LoadOrderLooseAllocation.fecha_elaboracion.is_null(True)
        loose_null_packaging = LoadOrderLooseAllocation.fecha_envasado.is_null(True)
        for allocation in LoadOrderLooseAllocation.select().where(
            loose_null_lote | loose_null_date | loose_null_packaging
        ):
            line = _line_for_content(
                allocation.order_id,
                allocation.destination_id,
                allocation.product_id,
            )
            if line is None:
                continue
            changed = False
            if allocation.lote is None and line.lote:
                allocation.lote = line.lote
                changed = True
            if allocation.fecha_elaboracion is None and line.fecha_elaboracion:
                allocation.fecha_elaboracion = line.fecha_elaboracion
                changed = True
            if allocation.fecha_envasado is None and line.fecha_envasado:
                allocation.fecha_envasado = line.fecha_envasado
                changed = True
            if changed:
                allocation.save(
                    only=[
                        LoadOrderLooseAllocation.lote,
                        LoadOrderLooseAllocation.fecha_elaboracion,
                        LoadOrderLooseAllocation.fecha_envasado,
                    ]
                )


def _backfill_product_classification(database) -> None:
    from app.models.masters import Product
    from app.services.product_classification_service import analyze_legacy_product

    with database.atomic():
        for product in Product.select().order_by(Product.id):
            inference = analyze_legacy_product(product.name)
            original_kind = product.product_kind
            original_source = product.classification_source
            original_weight_source = product.weight_source
            original_weight = product.peso_unitario_kg
            if product.classification_source != "manual":
                product.product_kind = inference.product_kind
                product.classification_source = "inferido"
            if product.weight_source != "manual":
                if product.weight_source is None and product.peso_unitario_kg and product.peso_unitario_kg > 0:
                    product.weight_source = "manual"
                else:
                    product.peso_unitario_kg = inference.peso_unitario_kg
                    product.weight_source = "inferido"
            product.review_required = (
                product.product_kind == "revisar"
                or (product.product_kind == "producto" and product.peso_unitario_kg <= 0)
            )
            # Sin este chequeo se escribian todos los productos en cada arranque
            # aunque no hubiera nada que corregir. Medido sobre el dump real:
            # 37 escrituras por arranque que no cambiaban nada.
            cambio = (
                product.product_kind != original_kind
                or product.classification_source != original_source
                or product.weight_source != original_weight_source
                or product.peso_unitario_kg != original_weight
            )
            if not cambio:
                continue
            product.save()


def _clients_with_pending_email_migration(client_model, email_model):
    """Clientes a los que el backfill de correos todavia tiene algo que hacerles.

    El corte va en SQL porque recorrer la cartera entera en cada arranque es lo
    que hacia lento al equipo: con el correo poblado, 851 clientes ya
    consolidados costaban 851 consultas en la segunda corrida, todas para
    descubrir que no habia nada que hacer.

    "Algo que hacer" es exactamente "no tener un ClientEmail activo y principal":

    - sin ninguna fila: hay que crearla;
    - con filas pero ninguna activa y principal: hay que promover una;
    - con una activa y principal: no hay nada que hacer.

    El caso masivo es el primero, y el filtro lo cubre entero sin recorrer en
    Python, que es lo que hacia el trabajo inutil. La normalizacion del correo
    sigue siendo de Python, asi que la consulta sola no alcanza: aca solo se
    prescignan los clientes que ya estan completos.

    Va con ``NOT IN`` y no con ``EXISTS`` porque ``Exists`` no existe en peewee 3
    y el proyecto esta en 3.17. La columna ``client_id`` es una FK sin null, asi
    que la subconsulta nunca devuelve null y el ``NOT IN`` no puede caer en el
    caso en que MySQL devuelve desconocido y excluye al cliente.
    """
    con_primario_activo = email_model.select(email_model.client_id).where(
        (email_model.active == True) & (email_model.is_primary == True)  # noqa: E712
    )
    return (
        client_model.select()
        .where(client_model.email.is_null(False))
        .where(client_model.id.not_in(con_primario_activo))
        .order_by(client_model.id)
    )


def _backfill_client_emails(database) -> None:
    from app.models.masters import Client, ClientEmail
    from app.services.client_email_service import ClientEmailService

    with database.atomic():
        for client in _clients_with_pending_email_migration(Client, ClientEmail):
            raw_email = (client.email or "").strip()
            if not raw_email:
                continue
            try:
                normalized = ClientEmailService.normalize_email(raw_email)
            except ValueError:
                continue
            # Si el correo ya existe y esta activo y es el principal, no hay nada
            # que hacer por este cliente. Sin este chequeo se corria una consulta
            # de "tiene primario" por cada uno de los clientes en cada arranque.
            existente = ClientEmail.get_or_none(
                (ClientEmail.client == client) & (ClientEmail.email == normalized)
            )
            if (
                existente is not None
                and existente.active
                and existente.is_primary
            ):
                continue
            has_primary = ClientEmail.select().where(
                (ClientEmail.client == client)
                & (ClientEmail.active == True)  # noqa: E712
                & (ClientEmail.is_primary == True)  # noqa: E712
            ).exists()
            row, _created = ClientEmail.get_or_create(
                client=client,
                email=normalized,
                defaults={
                    "label": "Legacy",
                    "is_primary": not has_primary,
                    "active": True,
                },
            )
            if not has_primary:
                row.active = True
                row.is_primary = True
                row.save()


def _consolidate_shared_client_addresses(database) -> None:
    from app.models.masters import Client, ClientAddress
    from app.services.client_service import CLIENT_ADDRESS_TYPE_SHARED, ClientService

    # Consolidar no hace nada por un cliente que ya tiene direccion compartida:
    # la funcion la devuelve tal cual. Pero el chequeo de "tiene compartida" se
    # pagaba con una consulta por cliente, o sea una por cada cliente de la
    # cartera en cada arranque. Se resuelve en una sola consulta.
    ya_consolidados = {
        fila.client_id
        for fila in ClientAddress.select(ClientAddress.client_id).where(
            ClientAddress.address_type == CLIENT_ADDRESS_TYPE_SHARED
        )
    }
    consulta = Client.select()
    if ya_consolidados:
        consulta = consulta.where(Client.id.not_in(list(ya_consolidados)))

    with database.atomic():
        for client in consulta.order_by(Client.id):
            ClientService.consolidate_identical_fiscal_delivery(client)


def _ensure_sqlite_index_integrity(database) -> None:
    if not _is_sqlite_database(database):
        return
    issues = [row[0] for row in database.execute_sql("PRAGMA integrity_check").fetchall()]
    if issues == ["ok"]:
        return
    if issues and all("index" in issue.lower() for issue in issues):
        database.execute_sql("REINDEX")
        issues = [row[0] for row in database.execute_sql("PRAGMA integrity_check").fetchall()]
        if issues == ["ok"]:
            return
    summary = "; ".join(issues[:3])
    raise RuntimeError(f"La base SQLite no supera integrity_check: {summary}")


def _ensure_pallet_sequence_index(database) -> None:
    table_name = "loadorderpallet"
    if any(
        index.unique and set(index.columns) == {"order_id", "sequence"}
        for index in database.get_indexes(table_name)
    ):
        return
    _execute_schema_statement(
        database,
        "CREATE UNIQUE INDEX `loadorderpallet_order_id_sequence` "
        "ON `loadorderpallet` (`order_id`, `sequence`)"
    )


def _ensure_account_movement_source_index(database) -> None:
    table_name = "clientaccountmovement"
    expected_columns = {"source_ref", "client_id", "movement_type", "is_reversal"}
    legacy_columns = {"load_order_id", "client_id", "movement_type", "is_reversal"}
    indexes = database.get_indexes(table_name)
    for index in indexes:
        if index.unique and set(index.columns) == legacy_columns:
            escaped_name = _escape_identifier(index.name)
            if _is_mysql_database(database):
                database.execute_sql(
                    f"ALTER TABLE `{table_name}` DROP INDEX `{escaped_name}`"
                )
            else:
                database.execute_sql(f"DROP INDEX IF EXISTS `{escaped_name}`")
    if any(index.unique and set(index.columns) == expected_columns for index in indexes):
        return
    _execute_schema_statement(
        database,
        "CREATE UNIQUE INDEX `clientaccountmovement_source_client_type_reversal` "
        "ON `clientaccountmovement` (`source_ref`, `client_id`, `movement_type`, `is_reversal`)"
    )


def _ensure_client_salesperson_index(database) -> None:
    table_name = "client"
    expected_columns = {"salesperson_id"}
    indexes = database.get_indexes(table_name)
    if any(set(index.columns) == expected_columns for index in indexes):
        return
    _execute_schema_statement(
        database, "CREATE INDEX `client_salesperson_id` ON `client` (`salesperson_id`)"
    )


def _ensure_load_order_destination_salesperson_index(database) -> None:
    table_name = "loadorderdestination"
    expected_columns = {"salesperson_id"}
    indexes = database.get_indexes(table_name)
    if any(set(index.columns) == expected_columns for index in indexes):
        return
    _execute_schema_statement(
        database,
        "CREATE INDEX `loadorderdestination_salesperson_id` "
        "ON `loadorderdestination` (`salesperson_id`)",
    )


def _ensure_budget_salesperson_index(database) -> None:
    table_name = "budget"
    expected_columns = {"salesperson_id"}
    indexes = database.get_indexes(table_name)
    if any(set(index.columns) == expected_columns for index in indexes):
        return
    _execute_schema_statement(
        database,
        "CREATE INDEX `budget_salesperson_id` ON `budget` (`salesperson_id`)",
    )


def _ensure_audit_user_index(database) -> None:
    table_name = "auditlog"
    expected_columns = {"user_id"}
    indexes = database.get_indexes(table_name)
    if any(set(index.columns) == expected_columns for index in indexes):
        return
    _execute_schema_statement(
        database, "CREATE INDEX `auditlog_user_id` ON `auditlog` (`user_id`)"
    )


def _ensure_client_payment_idempotency_index(database) -> None:
    """Garantiza la clave unica de idempotencia de pagos en bases existentes.

    ``create_tables`` no modifica tablas ya creadas, asi que el indice unico que
    declara el modelo hay que crearlo aparte. SQLite y MySQL permiten varios
    NULL en un indice unico, por lo que los recibos historicos no se bloquean.
    """
    table_name = "clientpayment"
    expected_columns = {"idempotency_key"}
    indexes = database.get_indexes(table_name)
    if any(
        index.unique and set(index.columns) == expected_columns for index in indexes
    ):
        return
    _execute_schema_statement(
        database,
        "CREATE UNIQUE INDEX `clientpayment_idempotency_key` "
        "ON `clientpayment` (`idempotency_key`)",
    )


def _ensure_budget_timing_index(database) -> None:
    """Deja el índice único de presupuesto en su versión por lugar de entrega.

    El índice de tres columnas impedía emitir la parte al contado y la diferida
    del mismo cliente; el de cuatro (con momento de facturación) impide emitir un
    presupuesto por cada dirección del cliente en la misma orden (#1009). Los
    dos se bajan antes de decidir nada: `create_tables` ya puede haber creado el
    nuevo, y quedarse con uno viejo bloquearía el segundo destino en tiempo de
    ejecución.
    """
    table_name = "budget"
    legacy_column_sets = (
        {"load_order_id", "client_id", "origin"},
        {"load_order_id", "client_id", "origin", "timing"},
    )
    expected_columns = {
        "load_order_id",
        "client_id",
        "delivery_address_id",
        "origin",
        "timing",
    }
    indexes = database.get_indexes(table_name)
    for index in indexes:
        if index.unique and set(index.columns) in legacy_column_sets:
            escaped_name = _escape_identifier(index.name)
            if _is_mysql_database(database):
                database.execute_sql(
                    f"ALTER TABLE `{table_name}` DROP INDEX `{escaped_name}`"
                )
            else:
                database.execute_sql(f"DROP INDEX IF EXISTS `{escaped_name}`")
    if any(index.unique and set(index.columns) == expected_columns for index in indexes):
        return
    _execute_schema_statement(
        database,
        "CREATE UNIQUE INDEX `budget_load_order_client_delivery_address_origin_timing` "
        "ON `budget` (`load_order_id`, `client_id`, `delivery_address_id`, `origin`, `timing`)"
    )


def _backfill_budget_delivery_address(database) -> None:
    """Asigna el lugar de entrega a los presupuestos de orden que no lo tienen (#1009).

    Solo cuando no hay ambigüedad: el cliente tiene un único destino en esa
    orden. Un presupuesto heredado que agrupa varios destinos del mismo cliente
    queda en NULL y se sigue leyendo como "todos los destinos del cliente"; no
    se reescriben documentos ya emitidos. Es una sola sentencia y, una vez
    hecha, no vuelve a encontrar filas que tocar.
    """
    tables = set(database.get_tables())
    if not {"budget", "loadorderdestination"} <= tables:
        return
    columns = {column.name for column in database.get_columns("budget")}
    if "delivery_address_id" not in columns:
        return
    database.execute_sql(
        "UPDATE `budget` SET `delivery_address_id` = ("
        " SELECT MIN(d.`delivery_address_id`) FROM `loadorderdestination` d"
        " WHERE d.`order_id` = `budget`.`load_order_id`"
        " AND d.`client_id` = `budget`.`client_id`"
        ") WHERE `origin` = 'load_order'"
        " AND `delivery_address_id` IS NULL"
        " AND `load_order_id` IS NOT NULL"
        " AND ("
        " SELECT COUNT(*) FROM `loadorderdestination` d"
        " WHERE d.`order_id` = `budget`.`load_order_id`"
        " AND d.`client_id` = `budget`.`client_id`"
        ") = 1"
    )


def _ensure_return_line_timing_index(database) -> None:
    """Reemplaza el indice unico de devoluciones por su version con momento de factura.

    El indice de dos columnas (cierre, renglón) no permite devolver el mismo
    producto en el mismo cierre desde las dos partes de una orden partida.
    """
    table_name = "loadorderreturnline"
    legacy_columns = {"closure_id", "order_product_id"}
    expected_columns = {"closure_id", "order_product_id", "timing"}
    indexes = database.get_indexes(table_name)
    if any(index.unique and set(index.columns) == expected_columns for index in indexes):
        return
    for index in indexes:
        if index.unique and set(index.columns) == legacy_columns:
            escaped_name = _escape_identifier(index.name)
            if _is_mysql_database(database):
                database.execute_sql(
                    f"ALTER TABLE `{table_name}` DROP INDEX `{escaped_name}`"
                )
            else:
                database.execute_sql(f"DROP INDEX IF EXISTS `{escaped_name}`")
    _execute_schema_statement(
        database,
        "CREATE UNIQUE INDEX `loadorderreturnline_closure_order_product_timing` "
        "ON `loadorderreturnline` (`closure_id`, `order_product_id`, `timing`)"
    )


def _normalize_legacy_pallet_rows(database) -> None:
    from app.models.load_orders import LoadOrderPallet

    # La funcion solo tiene trabajo donde un pallet trae quantity distinta de 1:
    # ahi lo expande en varias filas de quantity 1 y renumera la secuencia. Si
    # todo el historico ya esta normalizado, no hay nada que hacer.
    #
    # Sin este filtro recorreria TODAS las ordenes con pallets y guardaria cada
    # fila dos veces, en cada arranque, sin cambiar un solo valor. Medido sobre el
    # dump real: 1.050 pallets, ~2.100 escrituras por arranque, 3,5 s.
    order_ids = [
        row.order_id
        for row in LoadOrderPallet.select(LoadOrderPallet.order_id)
        .where(LoadOrderPallet.quantity != 1)
        .distinct()
    ]
    if not order_ids:
        return
    with database.atomic():
        for order_id in order_ids:
            rows = list(
                LoadOrderPallet.select()
                .where(LoadOrderPallet.order == order_id)
                .order_by(LoadOrderPallet.id)
            )
            expanded_rows = []
            for temporary_sequence, row in enumerate(rows, start=1):
                original_quantity = max(int(row.quantity or 1), 1)
                row.sequence = -temporary_sequence
                row.quantity = 1
                row.save()
                expanded_rows.append(row)
                for _ in range(1, original_quantity):
                    expanded_rows.append(
                        LoadOrderPallet.create(
                            order=order_id,
                            pallet_type=row.pallet_type,
                            sequence=-(len(rows) + len(expanded_rows)),
                            measure=row.measure,
                            weight=row.weight,
                            quantity=1,
                            observations=row.observations,
                        )
                    )
            for sequence, row in enumerate(expanded_rows, start=1):
                row.sequence = sequence
                row.save()


MONEY_FLOAT_COLUMNS = {
    "clientpayment": {"amount"},
    "clientpaymentdetail": {"amount"},
    "clientaccountmovement": {
        "amount",
        "net_amount",
        "discount_amount",
        "vat_amount",
        "total_amount",
    },
}


def _mysql_money_column_needs_fractional_fix(
    database, table_name: str, column_name: str, existing_column
) -> bool:
    if not _is_mysql_database(database):
        return False
    if column_name not in MONEY_FLOAT_COLUMNS.get(table_name, set()):
        return False

    data_type = str(getattr(existing_column, "data_type", "") or "").strip().lower()
    if not data_type:
        return False
    if any(token in data_type for token in ("double", "float", "real")):
        return False
    if data_type.startswith("decimal") or data_type.startswith("numeric"):
        import re

        match = re.search(r"\((\d+)\s*,\s*(\d+)\)", data_type)
        # Si el driver no informa escala, no tocamos una columna DECIMAL sana.
        return bool(match and int(match.group(2)) == 0)
    return any(
        token in data_type
        for token in ("int", "bigint", "smallint", "mediumint", "tinyint")
    )


def _repair_payment_movement_amounts(database) -> None:
    """Repara movimientos de pagos legacy redondeados usando el recibo como fuente."""
    from app.models.accounting import ClientAccountMovement
    from app.models.payments import ClientPayment

    query = (
        ClientAccountMovement.select(ClientAccountMovement, ClientPayment)
        .join(ClientPayment)
        .where(
            ClientAccountMovement.movement_type.in_(
                (
                    ClientAccountMovement.TYPE_PAYMENT,
                    ClientAccountMovement.TYPE_PAYMENT_REVERSAL,
                )
            )
        )
    )
    with database.atomic():
        for movement in query:
            expected = (
                -float(movement.payment.amount)
                if movement.movement_type == ClientAccountMovement.TYPE_PAYMENT
                else float(movement.payment.amount)
            )
            if abs(float(movement.total_amount or 0) - expected) < 0.005:
                continue
            movement.amount = expected
            movement.net_amount = expected
            movement.total_amount = expected
            movement.save(only=[
                ClientAccountMovement.amount,
                ClientAccountMovement.net_amount,
                ClientAccountMovement.total_amount,
            ])


def _mysql_error_code(exc: Exception) -> int | None:
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    return None


#: MySQL responde estos codigos cuando la sentencia no fallo: otra sentencia
#: equivalente ya se aplico. 1060 columna duplicada, 1061 indice duplicado,
#: 1062 entrada duplicada al agregar un indice unico.
MYSQL_ALREADY_APPLIED = {1060, 1061, 1062}


def _execute_schema_statement(database, sql: str, params=None) -> bool:
    """Ejecuta una sentencia de esquema tolerando la carrera entre puestos.

    Desde #717 la migracion se puede aplicar desde el arranque. Dos puestos de
    un mismo cliente pueden abrir la actualizacion al mismo tiempo y correr la
    misma migracion: el segundo llega y la columna ya esta. MySQL responde 1060
    y, sin este manejo, el operador ve un error confuso en vez de entrar.

    Devuelve ``False`` cuando la sentencia no hizo falta porque otro puesto la
    aplico primero. Cualquier otro error se propaga.
    """
    try:
        if params is None:
            database.execute_sql(sql)
        else:
            database.execute_sql(sql, params)
        return True
    except Exception as exc:
        if _mysql_error_code(exc) in MYSQL_ALREADY_APPLIED:
            logger.info(
                "Otro puesto aplico antes la sentencia de esquema: %s", sql
            )
            return False
        raise


def _ensure_model_columns(database, model) -> None:
    table_name = model._meta.table_name
    existing_columns = {column.name: column for column in database.get_columns(table_name)}
    for field in model._meta.sorted_fields:
        if field.primary_key:
            continue
        column_name = field.column_name
        existing_column = existing_columns.get(column_name)
        if existing_column is None:
            if _execute_schema_statement(
                database,
                f"ALTER TABLE `{_escape_identifier(table_name)}` "
                f"ADD COLUMN `{_escape_identifier(column_name)}` {_field_sql(field)} NULL",
            ):
                _backfill_column_default(database, table_name, column_name, field)
            continue
        if not field.null and existing_column.null:
            _backfill_column_default(database, table_name, column_name, field)
        if _mysql_money_column_needs_fractional_fix(
            database, table_name, column_name, existing_column
        ):
            null_sql = "NULL" if field.null else "NOT NULL"
            database.execute_sql(
                f"ALTER TABLE `{_escape_identifier(table_name)}` "
                f"MODIFY COLUMN `{_escape_identifier(column_name)}` DOUBLE {null_sql}"
            )
            continue
        if field.null and existing_column.null is False:
            if _supports_modify_column(database):
                database.execute_sql(
                    f"ALTER TABLE `{_escape_identifier(table_name)}` "
                    f"MODIFY COLUMN `{_escape_identifier(column_name)}` {_field_sql(field)} NULL"
                )
            elif _is_sqlite_database(database):
                _sqlite_drop_not_null(database, table_name, column_name)


def _backfill_column_default(database, table_name: str, column_name: str, field) -> None:
    default = field.default
    if default is not None and not callable(default):
        placeholder = getattr(database, "param", "?")
        database.execute_sql(
            f"UPDATE `{_escape_identifier(table_name)}` "
            f"SET `{_escape_identifier(column_name)}` = {placeholder} "
            f"WHERE `{_escape_identifier(column_name)}` IS NULL",
            (int(default) if isinstance(default, bool) else default,),
        )


def _field_sql(field) -> str:
    if isinstance(field, ForeignKeyField):
        return "INTEGER"
    if isinstance(field, CharField):
        return f"VARCHAR({field.max_length or 255})"
    if isinstance(field, TextField):
        return "TEXT"
    if isinstance(field, BooleanField):
        return "BOOL"
    if isinstance(field, DateTimeField):
        return "DATETIME"
    if isinstance(field, DateField):
        return "DATE"
    if isinstance(field, DecimalField):
        return f"DECIMAL({field.max_digits},{field.decimal_places})"
    if isinstance(field, FloatField):
        return "DOUBLE"
    if isinstance(field, IntegerField):
        return "INTEGER"
    return "TEXT"


def _escape_identifier(value: str) -> str:
    return value.replace("`", "``")


def _supports_modify_column(database) -> bool:
    return _is_mysql_database(database)


def _sqlite_drop_not_null(database, table_name: str, column_name: str) -> None:
    foreign_keys_were_enabled = bool(database.execute_sql("PRAGMA foreign_keys").fetchone()[0])
    if foreign_keys_were_enabled:
        database.execute_sql("PRAGMA foreign_keys = OFF")
    try:
        migrate(SqliteMigrator(database).drop_not_null(table_name, column_name))
    finally:
        if foreign_keys_were_enabled:
            database.execute_sql("PRAGMA foreign_keys = ON")


def _sqlite_drop_column(database, table_name: str, column_name: str) -> None:
    foreign_keys_were_enabled = bool(database.execute_sql("PRAGMA foreign_keys").fetchone()[0])
    if foreign_keys_were_enabled:
        database.execute_sql("PRAGMA foreign_keys = OFF")
    try:
        migrate(SqliteMigrator(database).drop_column(table_name, column_name))
    finally:
        if foreign_keys_were_enabled:
            database.execute_sql("PRAGMA foreign_keys = ON")


def _drop_legacy_production_kilos(database) -> None:
    """Retira los kg por turno de produccion (#580).

    En planta no se pueden medir los kg de mandioca procesada ni los de fecula
    producida por turno, asi que la pantalla terminaba cargando numeros
    inventados que despues alimentaban un rendimiento real engañoso. A pedido
    del owner esos datos se descartan.

    Primero se borran los partes que quedaron sin bolsas, porque sin lineas no
    representan produccion. Despues se eliminan las columnas: ademas estaban
    declaradas NOT NULL sin default, con lo cual impedirian registrar los
    partes nuevos. La operacion es idempotente: si las columnas ya no existen,
    no vuelve a hacer nada.
    """
    from app.models.production import ProductionBag, ProductionPart

    table_name = ProductionPart._meta.table_name
    if not hasattr(database, "get_tables") or table_name not in database.get_tables():
        return
    existing_columns = {column.name for column in database.get_columns(table_name)}
    legacy_columns = ("cassava_processed_kg", "starch_produced_kg")
    if not any(column in existing_columns for column in legacy_columns):
        return

    bagged_part_ids = {row[0] for row in ProductionBag.select(ProductionBag.part_id).tuples()}
    for part in ProductionPart.select(ProductionPart.id, ProductionPart.shift):
        if part.id not in bagged_part_ids:
            ProductionPart.delete().where(ProductionPart.id == part.id).execute()

    for column_name in legacy_columns:
        if column_name not in existing_columns:
            continue
        if _is_mysql_database(database):
            database.execute_sql(
                f"ALTER TABLE `{_escape_identifier(table_name)}` "
                f"DROP COLUMN `{_escape_identifier(column_name)}`"
            )
        elif _is_sqlite_database(database):
            _sqlite_drop_column(database, table_name, column_name)
