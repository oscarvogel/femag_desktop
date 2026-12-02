# Validación del pagaré nativo contra la base real (#1004)

Fecha: **02/12/2026**. Qué se validó, cómo y qué quedó sin validar.

## Qué se probó

El pagaré emitido por FEMAG Desktop, contra un **MariaDB real** (no SQLite),
con el dump vivo de `femagfab` importado:

1. La numeración sigue la serie viva del legacy.
2. Emitir suma **exactamente** el importe en «A cobrar» del productor.
3. Emitir **no** suma en «A pagar»: el pagaré es crédito del productor.
4. El pendiente del pagaré es exactamente el importe emitido.
5. La posición y el libro cuadran.

## Entorno

| Qué | Dónde |
|---|---|
| Dump del legacy | `C:\Users\Usuario\Downloads\femagfab.sql` (02/12/2026, 4.947.706 bytes) |
| Motor | MariaDB 11.8.6 en WSL (`wsl -u root`), no se tocó el de producción |
| Base del legacy | `femagfab` (copia importada del dump) |
| Base de FEMAG de prueba | `femag_pagare_test` (esquema creado por la app) |
| Acceso desde Windows | proxy `socat` en WSL, puerto 3307 → 3306 |
| Usuario de prueba | `femagtest` / `femagtest` (solo sobre las dos bases de prueba) |

La base de producción `femag_desktop` **no se tocó**: ni datos, ni esquema, ni
puerto. El proxy escucha en 3307 y el servicio MariaDB sigue en 3306.

## Comandos

```powershell
# 1. Importar el dump en MariaDB de WSL
wsl -u root -e bash -lc "cp /mnt/c/Users/Usuario/Downloads/femagfab.sql /tmp/ && \
  mariadb -u root -e 'CREATE DATABASE IF NOT EXISTS femagfab' && \
  mariadb -u root femagfab < /tmp/femagfab.sql"

# 2. Exponerlo a Windows sin tocar la configuracion de produccion
wsl -u root -e bash -lc "setsid nohup socat TCP-LISTEN:3307,fork,reuseaddr \
  TCP:127.0.0.1:3306 < /dev/null > /tmp/socat3307.log 2>&1 & disown"

# 3. La validacion
python scripts/validate_issue_1004_pagare_base_real.py
```

## Resultado

```
Importando el legacy con el importador de la aplicacion...
  Productores: 0 nuevos, 0 unificados por nombre, 0 actualizados, 1140 sin cambios, 2 descartados.
  Documentos: 0 tickets y 0 pagarés nuevos; 241 ya estaban importados.
  Excluidos por falta de datos: 6 por $ 1.696.085,45.
  Saldos iniciales abiertos en el libro: 0.

Pagarés vivos en femagfab.documentos: 144
MAX(documentos.CODIGO) vivo: 637
Número propuesto por FEMAG Desktop: 0640

Productor de prueba: FERNANDES VICTOR (id 309)
  antes   -> a pagar 0.00 | a cobrar 300000.00 | neto -300000.00 | libro -300000.00
  pagaré emitido: 0640 por 1500000.00
  despues -> a pagar 0.00 | a cobrar 1800000.00 | neto -1800000.00 | libro -1800000.00

OK: todas las invariantes se cumplen contra la base real.
```

La primera corrida (desde cero) importó 1115 productores, 187 tickets y 54
pagarés con saldo, y abrió 241 saldos iniciales en el libro.

### Lectura de los números

El productor FERNANDES VICTOR tenía un pagaré importado (0637, $ 300.000). Al
emitir el pagaré 0640 por $ 1.500.000:

- «A cobrar» pasa de 300.000 a 1.800.000: **+1.500.000, el importe exacto**.
- «A pagar» no se mueve: el pagaré no es deuda de la empresa.
- El **neto a pagar** de la empresa baja de -300.000 a -1.800.000: el pagaré es
  crédito del productor, es decir, le resta deuda a la empresa.
- El saldo del **libro** (movimientos) da exactamente lo mismo que la posición:
  **-1.800.000 en los dos**. No hay diferencia entre pantalla y libro.

## Lo que esta validacion NO cubre

- **El legacy en vivo.** Lo que se midió es el **dump** del 02/12/2026. La
  configuración efectiva del puesto apunta a `127.0.0.1:3308` y no hay nada
  escuchando ahí, así que la app no puede leer el legacy real en este momento.
  Con el legacy accesible, la lectura del máximo vivo es la misma consulta
  (`MAX(documentos.CODIGO)`) que ya se ejecutó sobre el dump.
- **La compensación** (#1005): todavía no existe, así que un pagaré con
  compensación encima se puede anular. Esa validación pasa a #1005.
- **La retención** (#1006): todavía no existe.
- **La impresión en papel.** El PDF se verificó contra la foto del pagaré
  firmado (0636): coinciden el número, la fecha, el importe en letras, el
  código del legacy, el DNI, el texto legal y la línea de firma. No se probó
  en una impresora real.

## Detalle de numeracion que conviene conocer

**Proponer el número ya lo reserva.** Si el operador abre el diálogo de
emisión y cancela, ese número queda consumido: en la serie aparece un hueco,
pero **ningún número se repite nunca**. Es el precio de garantizar que dos
pagarés no compartan número, y es el motivo por el que el importador excluye
el pagaré del legacy con el mismo número (#1004) en vez de pisarlo.
