# godot-save-doctor

[English](README.md) · [한국어](README.ko.md) · [日本語](README.ja.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md)

Una CLI sin conexión que inspecciona archivos de guardado de Godot: los
comprueba contra un esquema, previsualiza migraciones basadas en reglas
y ordena candidatos de recuperación cuando existen varios archivos de
guardado o copias de seguridad. Está pensada para CI, soporte al cliente
y depurar el guardado de un jugador sin ejecutar el juego.

Es una herramienta no oficial. No está afiliada al proyecto Godot ni
cuenta con su respaldo.

## Lo que no hace

- **No recupera ni repara guardados automáticamente.** `triage` solo
  ordena los archivos candidatos y explica por qué; elegir y restaurar
  un archivo sigue siendo tu decisión.
- **Nunca modifica el archivo original.** `check` y `triage` son de
  solo lectura. `migrate` muestra una vista previa por defecto y solo
  escribe en un archivo nuevo que indiques con `--output`; escribir
  sobre el original se rechaza incluso con `--force`.
- **Nunca imprime los valores del guardado.** Los informes contienen
  solo rutas de archivo, códigos de comprobación, números de línea y
  rutas de clave, así que un informe puede compartirse sin filtrar datos
  del jugador. (En una vista previa de migración pueden mostrarse los
  valores de tu propio archivo de reglas; los del guardado, no.)
- **Los formatos binarios no están soportados.** Solo se leen formatos
  de texto: JSON, ConfigFile (`.cfg`) y recursos de texto (`.tres`).
  Los archivos binarios como `.res` se reportan como no soportados en
  lugar de provocar un fallo.

## Requisitos

- Python 3.9 o posterior
- Sin dependencias de terceros (solo la biblioteca estándar de Python)

## Instalación y ejecución

Clona el repositorio y ejecútalo directamente:

```bash
python3 godot_save_doctor.py check save.json
```

O instálalo y usa el comando de consola:

```bash
pip install .
godot-save-doctor check save.json
```

## Uso

```text
godot-save-doctor check <path...> [options]
godot-save-doctor migrate <file> --rules FILE [--output FILE] [--force] [--format text|json]
godot-save-doctor triage <path...> [--schema FILE] [--format text|json]
godot-save-doctor init-schema [path]
godot-save-doctor init-rules [path]
godot-save-doctor --version
godot-save-doctor --help
```

### `check`

Comprueba uno o más archivos de guardado en busca de corrupción y, con
`--schema`, de violaciones del esquema.

| Opción | Significado |
| --- | --- |
| `--schema FILE` | Validar contra un archivo JSON de esquema (ver abajo) |
| `--input-format auto\|json\|config\|tres` | Formato de entrada; `auto` (por defecto) decide por la extensión interior tras quitar un sufijo de copia (`.bak`, `.old`, `.tmp`, `.corrupt.bak`), así que `save.json.bak` se lee como JSON |
| `--format text\|json` | Formato de salida (por defecto `text`) |
| `--fail-on error\|warning\|never` | Severidad mínima que hace que el código de salida sea 1 (por defecto `error`) |
| `--max-file-mb N` | Señalar archivos de más de `N` MB (por defecto `16`; superar el límite es una advertencia y el análisis continúa, pero los archivos de más de 64 MB son un error y no se analizan) |
| `--project-root DIR` | Para archivos `.tres`, verificar que las rutas `res://` de `ext_resource` existan bajo `DIR` |

### `migrate`

Previsualiza una migración basada en reglas de un archivo de guardado.
Sin `--output` no se escribe nada; la vista previa enumera cada cambio
(operación y ruta de clave). Con `--output FILE` el resultado se
escribe en ese archivo nuevo. La ruta de salida debe diferir de la del
original (se rechaza incluso con `--force`), y un archivo de salida ya
existente se rechaza salvo que se dé `--force`. Si la versión del
guardado no coincide con `from_version` de las reglas, el comando avisa,
no escribe nada y sale con código 1.

Serialización: los resultados JSON y ConfigFile se reescriben por
completo; en `.tres` solo se reemplazan las líneas de propiedades de la
sección `[resource]` y el resto de líneas se conserva literalmente.

### `triage`

Ordena varios archivos candidatos (por ejemplo `save.json`,
`save.json.bak` y un autoguardado) como candidatos de recuperación. Cada
candidato recibe una puntuación, un veredicto (`viable`,
`questionable` o `unusable`) y las razones. No se modifica ni se restaura
nada; la clasificación es un consejo para una persona o un script de
soporte. El código de salida es 1 cuando ningún candidato es `viable`.

La puntuación es determinista:

| Señal | Puntos |
| --- | --- |
| Se analiza correctamente | 40 |
| Supera el esquema (con `--schema`); sin esquema se usa en su lugar la completitud estructural y el informe lo indica | 25 |
| No está vacío y su tamaño es plausible | 15 |
| Recencia, en clasificación relativa entre los candidatos (los archivos más nuevos puntúan más) | 10 |
| El nombre no es de archivo temporal (`.tmp`); los nombres de copia como `.bak` no se penalizan | 10 |

Los empates se resuelven a favor del archivo más nuevo. Veredictos:
`viable` significa que el archivo se analiza, no tiene errores y obtiene
al menos 70 puntos; `questionable`, que se analiza y obtiene al menos
40; cualquier otro caso es `unusable`.

### `init-schema` e `init-rules`

Imprimen una plantilla de esquema o de reglas de migración en la salida
estándar, o la escriben en la ruta indicada. La escritura se niega a
sobrescribir un archivo existente.

### Códigos de salida

| Código | Significado |
| --- | --- |
| 0 | Sin hallazgos en o por encima de la severidad `--fail-on` (en `triage`: al menos un candidato `viable`) |
| 1 | Hallazgos en o por encima de la severidad `--fail-on`; en `triage`, ningún candidato `viable`; en `migrate`, versión no coincidente |
| 2 | Error de uso o de E/S, incluido un archivo de entrada inexistente |

## Qué comprueba

Los hallazgos llevan un código de comprobación (`GSD001`–`GSD034`,
tabla siguiente; en 0.1.0 la tabla aún puede cambiar) y una severidad
`error`, `warning` o `info`. Las categorías incluyen:

- Archivos vacíos, contenido binario / bytes NUL, UTF-8 no válido, un
  BOM UTF-8, archivos por encima del límite `--max-file-mb` y
  extensiones no soportadas.
- JSON: errores de sintaxis con línea y columna (incluida una pista
  cuando el archivo parece truncado), claves duplicadas, literales
  `NaN` / `Infinity` y profundidad de anidamiento excesiva.
- ConfigFile (`.cfg`): errores de sintaxis, secciones o claves
  duplicadas y literales Variant no válidos.
- Recursos de texto (`.tres`): falta la cabecera `gd_resource`, un
  valor `format` inesperado, id de `ext_resource` duplicados,
  propiedades duplicadas y, con `--project-root`, rutas `res://` que no
  existen.
- Violaciones del esquema: campos obligatorios ausentes, tipos
  incorrectos, valores fuera de `min`/`max`, cadenas más cortas que
  `min_length`, valores fuera de `enum`, matrices con menos de
  `min_items`, claves de nivel superior desconocidas y una versión de
  guardado que no coincide con el esquema.

Las claves y secciones duplicadas son advertencias y gana el valor
posterior (claves JSON duplicadas, secciones/claves ConfigFile
duplicadas y propiedades `.tres` duplicadas).

| Código | Severidad | Significado |
| --- | --- | --- |
| `GSD001` | error | archivo vacío |
| `GSD002` | error | contenido binario / bytes NUL |
| `GSD003` | error | UTF-8 no válido |
| `GSD004` | warning | BOM UTF-8 presente |
| `GSD005` | warning / error | tamaño por encima del límite (error si supera 64 MB, análisis rechazado) |
| `GSD006` | error | formato no soportado |
| `GSD007` | error | error de sintaxis JSON |
| `GSD008` | warning | clave JSON duplicada |
| `GSD009` | error | literal NaN / Infinity |
| `GSD010` | error | anidamiento excesivo |
| `GSD011` | error / warning | error de sintaxis ConfigFile |
| `GSD012` | warning | sección duplicada |
| `GSD013` | warning | clave duplicada |
| `GSD014` | error | literal Variant no válido |
| `GSD015` | error / warning | cabecera `.tres` ausente o duplicada |
| `GSD016` | warning | valor format de `.tres` inesperado |
| `GSD017` | error | id de recurso duplicado |
| `GSD018` | warning / error | ruta `res://` ausente o fuera de la raíz del proyecto |
| `GSD019` | warning | propiedad `.tres` duplicada |
| `GSD020` | error | esquema: falta un campo obligatorio |
| `GSD021` | error | esquema: tipo incorrecto |
| `GSD022` | error | esquema: violación de rango/longitud |
| `GSD023` | error | esquema: violación de enum |
| `GSD024` | warning / error | esquema: clave desconocida |
| `GSD025` | error | esquema: versión no coincidente |
| `GSD026` | error | esquema: tipo raíz incorrecto |
| `GSD027` | error | operación de migración fallida |
| `GSD028` | warning | sección `.tres` desconocida |
| `GSD029` | warning | load_steps no coincidente |
| `GSD030` | warning | uid mal formado |
| `GSD031` | error / warning | sin sección `[resource]` (o duplicada) |
| `GSD032` | warning | recurso ext/sub sin id |
| `GSD033` | error | propiedad fuera de toda sección |
| `GSD034` | warning | referencia ExtResource/SubResource desconocida |

Con `--format json`, el informe es un único objeto JSON:
`{tool, version, command, files: [{path, format, ok, findings: [{code,
severity, message, line?, key?}]}], summary: {files, errors, warnings,
infos}}`.

## Formato del esquema

Un esquema es un archivo JSON que describe la estructura de guardado que
esperas:

```json
{
  "root_type": "object",
  "version": {"path": "version", "expected": 2},
  "fields": {
    "player.name": {"type": "string", "required": true, "min_length": 1},
    "player.hp": {"type": "number", "min": 0, "max": 9999},
    "mode": {"type": "string", "enum": ["story", "hard"]},
    "inventory": {"type": "array", "min_items": 0}
  },
  "unknown_keys": "warn",
  "known_keys": ["version", "player", "mode", "inventory"]
}
```

- `root_type` es el tipo esperado del valor de nivel superior del
  guardado (normalmente `object`); usa los mismos nombres de tipo
  enumerados abajo.
- Las rutas de campo usan notación con puntos. En guardados ConfigFile
  la ruta es `section.key`; en guardados `.tres` es
  `resource.<propiedad>`.
- Los tipos son `string`, `number`, `integer`, `boolean`, `array`,
  `object`, `null` y `any`. Un booleano no se acepta como número.
- `version` nombra el campo que contiene la versión del formato de
  guardado y el valor esperado; una discrepancia se reporta.
- Cada entrada de `fields` es obligatoria por defecto (`required` vale
  `true` por defecto); usa `"required": false` para campos opcionales.
- `unknown_keys` acepta `"warn"` (advertencia), `"error"` o `"ignore"`
  (el valor por defecto si se omite). Junto con `known_keys` reporta las
  claves de nivel superior que no están en la lista conocida.

Ejecuta `godot-save-doctor init-schema` para obtener una plantilla
inicial.

## Formato de las reglas de migración

Un archivo de reglas describe un paso de versión:

```json
{
  "from_version": 1,
  "to_version": 2,
  "version_path": "version",
  "operations": [
    {"op": "rename", "from": "gold", "to": "coins"},
    {"op": "set_default", "path": "settings.volume", "value": 0.8},
    {"op": "set", "path": "mode", "value": "story"},
    {"op": "remove", "path": "legacy_flag"},
    {"op": "clamp", "path": "player.hp", "min": 0, "max": 9999},
    {"op": "coerce", "path": "level", "to": "integer"}
  ]
}
```

Operaciones: `rename` (mover un valor a una nueva ruta de clave),
`set_default` (establecer solo si falta), `set` (establecer sin
condiciones), `remove`, `clamp` (limitar un número a `min`/`max`) y
`coerce` (convertir el tipo de un valor; `to` es uno de `integer`,
`number`, `string` o `boolean`). Las rutas usan la misma
notación con puntos que los esquemas. Ejecuta
`godot-save-doctor init-rules` para obtener una plantilla inicial.

Ejemplo: primero la vista previa y luego escribir en un archivo nuevo.

```bash
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json
godot-save-doctor migrate save.json --rules rules-v1-to-v2.json --output save-v2.json
godot-save-doctor check save-v2.json --schema schema-v2.json
```

## Ejemplo de CI (GitHub Actions)

```yaml
- name: Check fixture saves
  run: |
    python3 godot_save_doctor.py check example/save_v2.json \
      --schema example/schema.json --format json
```

El código de salida hace fallar el trabajo cuando los hallazgos alcanzan
la severidad `--fail-on`, lo que permite usar `check` como puerta de
regresión para fixtures de guardado y reglas de migración.

## Limitaciones

- Solo formatos de texto (JSON, ConfigFile `.cfg`, `.tres`). Los
  guardados binarios (`.res`, la serialización Variant binaria de Godot,
  guardados cifrados) se reportan como no soportados; no se analizan ni
  se convierten.
- `triage` ordena candidatos; no repara un archivo dañado ni fusiona
  datos de varios archivos.
- Los archivos de esquema y reglas describen la estructura de guardado
  de tu juego; la herramienta no puede inferirlos de un archivo de
  guardado.
- Un archivo que supera todas las comprobaciones puede seguir siendo
  semánticamente incorrecto para tu juego (por ejemplo, un número válido
  en un estado de juego imposible). El esquema reduce este riesgo, pero
  no lo elimina.
- Aún no verificado en una máquina Windows real.

## Licencia

MIT. Consulta [LICENSE](LICENSE).
