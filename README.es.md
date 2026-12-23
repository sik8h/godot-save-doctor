# godot-save-doctor

[English](https://github.com/sik8h/godot-save-doctor/blob/main/README.md) · [한국어](https://github.com/sik8h/godot-save-doctor/blob/main/README.ko.md) · [日本語](https://github.com/sik8h/godot-save-doctor/blob/main/README.ja.md) · [简体中文](https://github.com/sik8h/godot-save-doctor/blob/main/README.zh-CN.md) · [Español](https://github.com/sik8h/godot-save-doctor/blob/main/README.es.md)

Una CLI sin conexión que inspecciona archivos de guardado de Godot: los
comprueba contra un esquema, previsualiza migraciones basadas en
reglas, ordena candidatos de recuperación cuando existen varios
archivos de guardado o copias de seguridad, resume las ranuras en
un `report` y compara dos guardados por ruta de clave. Está pensada
para CI, soporte al cliente
y depurar el guardado de un jugador sin ejecutar el juego.

Es una herramienta no oficial. No está afiliada al proyecto Godot ni
cuenta con su respaldo.

## Lo que no hace

- **No recupera ni repara guardados automáticamente.** `triage` solo
  ordena los archivos candidatos y explica por qué; elegir y restaurar
  un archivo sigue siendo tu decisión.
- **Nunca modifica el archivo original.** `check`, `triage`, `report` y
  `diff` son de solo lectura. `migrate` muestra una vista previa por defecto y solo
  escribe en un archivo nuevo que indiques con `--output`; escribir
  sobre el original se rechaza incluso con `--force`.
- **Nunca imprime los valores del guardado.** Los informes contienen
  solo rutas de archivo, códigos de comprobación, números de línea y
  rutas de clave, así que un informe puede compartirse sin filtrar datos
  del jugador. (En una vista previa de migración pueden mostrarse los
  valores de tu propio archivo de reglas; los del guardado, no. La
  única excepción es `diff --show-values`, que no puede activarse
  desde la configuración.) La salida de texto plano también escapa
  los caracteres de control en rutas, nombres de clave y mensajes,
  para que una clave manipulada no pueda repintar la terminal ni
  falsificar líneas del informe.
- **Los formatos binarios casi no están soportados.** Se leen formatos
  de texto: JSON, ConfigFile (`.cfg`) y recursos de texto (`.tres`).
  La única excepción son los marcos `FileAccess.store_var` de Godot 4,
  leídos estructuralmente con `check --input-format store-var` solo en
  archivos nombrados explícitamente (nunca se detectan automáticamente
  ni se escanean directorios). Otros archivos binarios como `.res` se
  reportan como no soportados en lugar de provocar un fallo. Un archivo `.res` nombrado
  explícitamente (incluidos los sufijos de copia) solo recibe un
  diagnóstico acotado de la cabecera: contenedor (`RSRC`/`RSCC`),
  versiones del motor y del formato binario y tipo raíz, o la
  aritmética de tamaños del envoltorio `RSCC`; el cuerpo nunca se
  analiza ni se descomprime, el archivo sigue sin estar soportado
  (`GSD006`), el escaneo de directorios omite `.res` y no existe
  `--input-format res`. Una cabecera dañada añade `GSD040`
  (error); una cabecera fuera del rango conocido añade `GSD041`
  (advertencia). Los UID y las rutas de la cabecera nunca se
  imprimen. Se admiten ambos diseños de
  `.tres`: `format=2` (Godot 3.x, id de recurso enteros) y
  `format=3` (Godot 4.x, id de texto); mezclar los estilos de
  id se reporta como `GSD039` (advertencia).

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
godot-save-doctor migrate <file> [--rules FILE] [--to-version N] [--schema FILE] [--output FILE] [--force] [--input-format auto|json|config|tres] [--format text|json] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE]
godot-save-doctor migrate-batch <path...> [--rules FILE] [--to-version N] [--schema FILE] [--expect-versions N,N,...] [--determinism-check] [--input-format auto|json|config|tres] [--format text|json] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor triage <path...> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N] [--top N]
godot-save-doctor report <path...> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor cloud-check <local> <cloud> [--schema FILE] [--input-format auto|json|config|tres] [--format text|json|html] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--config FILE] [--exclude GLOB] [--include-hidden] [--max-files N] [--max-total-mb N]
godot-save-doctor diff <old> <new> [--format text|json] [--show-values] [--ignore PATH] [--max-changes N] [--stat] [--exit-zero] [--input-format auto|json|config|tres] [--input-format-old auto|json|config|tres] [--input-format-new auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--strict-number-types] [--array-mode index|sequence] [--config FILE]
godot-save-doctor init-schema [path] [--from FILE ...] [--input-format auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--version-field PATH | --no-version] [--infer-enums] [--unknown-keys warn|error|ignore]
godot-save-doctor init-rules [path] [--from-diff OLD NEW ...] [--input-format auto|json|config|tres] [--max-file-mb N] [--project-root DIR] [--checksum auto|off] [--version-field PATH | --no-version] [--copy-values]
godot-save-doctor init-config [path]
godot-save-doctor completion bash|zsh|fish
godot-save-doctor --version
godot-save-doctor --help
```

### `check`

Comprueba uno o más archivos de guardado en busca de corrupción y, con
`--schema`, de violaciones del esquema.

| Opción | Significado |
| --- | --- |
| `--schema FILE` | Validar contra un archivo JSON de esquema (ver abajo) |
| `--input-format auto\|json\|config\|tres\|store-var` | Formato de entrada; `auto` (por defecto) decide por la extensión interior tras quitar un sufijo de copia (`.bak`, `.old`, `.tmp`, `.corrupt.bak`), así que `save.json.bak` se lee como JSON. `store-var` (solo `check`) lee marcos `FileAccess.store_var` de Godot 4 en archivos nombrados explícitamente; nunca se detecta automáticamente ni se busca en directorios |
| `--format text\|json\|github\|sarif\|html` | Formato de salida (por defecto `text`); `github` imprime anotaciones de GitHub Actions (`::error file=...,line=...,title=GSD...::...`), una por hallazgo, para CI; `sarif` imprime un informe JSON SARIF 2.1.0 puro (ruleId = código GSD, resumen en `runs[0].properties.summary`) para subir a code scanning; `html` imprime un informe HTML de un solo archivo (ver abajo). Nunca incluye valores del guardado |
| `--fail-on error\|warning\|never` | Severidad mínima que hace que el código de salida sea 1 (por defecto `error`) |
| `--max-file-mb N` | Señalar archivos de más de `N` MB (por defecto `16`; superar el límite es una advertencia y el análisis continúa, pero los archivos de más de 64 MB son un error y no se analizan) |
| `--project-root DIR` | Para archivos `.tres`, verificar que las rutas `res://` de `ext_resource` existan bajo `DIR` |
| `--checksum auto\|off` | Verificar los archivos de suma de comprobación (`<file>.sha256` / `<file>.md5`) si existen (por defecto `auto`); también en `migrate`, `triage`, `report`, `diff`, `init-schema` e `init-rules` |
| `--config FILE` | Leer ajustes de un archivo JSON de configuración (ver abajo; también en `migrate`, `triage`, `report` y `diff`) |
| `--baseline FILE` | Suprimir los hallazgos conocidos registrados en la línea base `FILE` (solo `check`; ver abajo) |
| `--write-baseline FILE` | Registrar los hallazgos actuales en la línea base `FILE` (activos + suprimidos; el código de salida sigue reflejando los activos; un archivo existente que no sea una línea base se rechaza salvo que se dé `--force`) |
| `--force` | Permitir que `--write-baseline` sobrescriba un archivo existente que no sea una línea base de esta herramienta (un archivo de entrada siempre se rechaza) |
| `--exclude GLOB` | Excluir rutas descubiertas que coincidan con `GLOB` al escanear directorios (repetible; también en `triage` y `report`; ver Escaneo de directorios) |
| `--include-hidden` | Incluir archivos/directorios ocultos al escanear directorios (también en `triage` y `report`) |
| `--max-files N` | Número máximo de archivos de guardado a procesar (por defecto `10000` en `check`, `1000` en `triage`, `100` en `report`; superarlo es un error de uso) |
| `--max-total-mb N` | Tamaño total máximo en MB de los archivos descubiertos en directorios (por defecto `512`) |
| `--watch` | Comprobación continua: sondea las entradas (archivos y/o directorios; también cuentan los archivos de esquema/baseline) y vuelve a ejecutar ante cualquier cambio. El cambio debe mantenerse estable durante un intervalo de sondeo, así no se informan guardados a medio escribir; si una entrada se borra se informa y se sigue vigilando. Ctrl-C detiene con código 0. Solo línea de comandos (nunca desde `--config`); no puede combinarse con `--write-baseline` ni `--format sarif`/`html` |
| `--watch-interval SECONDS` | Intervalo de sondeo de `--watch` en segundos (por defecto `1`) |
| `--watch-max-runs N` | Detiene `--watch` tras `N` ejecuciones incluida la primera (por defecto `0`: hasta Ctrl-C; el código de salida es el de la última ejecución) |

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

Cadenas de migración: el archivo de reglas puede contener en su
lugar `{"version_path": "version", "steps": [{"from": 1, "to": 2,
"operations": [...]}, {"from": 2, "to": 3, "operations": [...]}]}`.
La versión del guardado elige el paso inicial, los pasos se aplican
en memoria en orden y solo el resultado final se escribe en
`--output`. `--to-version N` se detiene en la versión `N` (por
defecto: la última versión alcanzable; si ya está ahí, no hace nada
y termina bien). Los huecos, las bifurcaciones (dos pasos desde una
misma versión), los pasos de bajada de versión y un `--to-version`
por debajo de la versión del guardado son errores de uso (código de
salida 2); un campo de versión ausente o no numérico aborta con
código 1. La vista previa imprime un resumen por paso (aplicados/
omitidos) y nunca valores del guardado; JSON añade un objeto
`chain`. `--schema FILE` valida el resultado migrado antes de
escribir nada, y los errores de esquema abortan la escritura. Los
archivos de reglas de un solo paso siguen funcionando igual.

### `migrate-batch`

Previsualiza la misma migración sobre muchas partidas a la vez:
archivos nombrados y/o directorios (escaneo recursivo,
`--max-files` por defecto 1000), y nunca escribe nada: no existe
la opción `--output`. Cada archivo se previsualiza por separado y
se informa con su formato, la versión antes/después, el número de
operaciones aplicadas/omitidas y los hallazgos; un archivo que no
se analiza, una versión que las reglas no cubren, una operación
fallida o un error de esquema marca solo ese archivo como fallido
y el resto continúa. `--rules`, `--to-version` y `--schema`
funcionan como en `migrate`, igual que `--config` (claves comunes,
`rules`, `schema`, `to_version` y las claves de escaneo de
directorios) y los archivos de suma (se muestran, nunca bloquean).
Código de salida 0 solo si todos los archivos se previsualizan sin
problemas, 1 si alguno falla y 2 para errores de uso antes de
empezar. Úselo para comprobar una nueva cadena de migración contra
toda una carpeta de partidas antes de publicarla.

Como puerta de fixtures de lanzamiento en CI, añade
`--expect-versions 1,2,3` (falla con código de salida 1 salvo que
haya al menos un fixture en cada versión listada; se informan las
versiones presentes, ausentes e inesperadas y el conteo por
versión), `--determinism-check` (previsualiza cada archivo dos
veces desde una lectura nueva y falla si algún resultado difiere;
la huella de comparación es interna y nunca se imprime) y
`--schema` (`schema_status` por archivo y conteos de
aprobados/fallidos/no comprobados). El informe JSON lleva los
mismos datos en `summary.gate` y la salida de texto termina con
`gate: PASS` o `gate: FAIL`. Las claves de configuración son
`expect_versions` (lista de números) y `determinism_check`
(true/false).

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

### `report`

Una vista general de todas las ranuras de guardado de una carpeta
(o de los archivos nombrados): estado por ranura (si se puede
analizar, número de errores/advertencias, versión del guardado,
tamaño, fecha de modificación, estado de la suma de comprobación,
aprobación del esquema con `--schema`, y puntuación y veredicto de
`triage`), la ranura recomendada (reutiliza la clasificación de
`triage`) y una matriz con el total de rutas de clave cambiadas
entre ranuras (reutiliza la comparación de `diff`, solo conteos:
los conteos de añadidas/eliminadas/cambiadas/con cambio de tipo por
par están en la lista `pairs` del JSON, y una ranura que no se puede
analizar muestra `-` / `null`). Nunca se imprimen valores del
guardado; el número de versión es metadato y se muestra. No se
modifica ni restaura nada. El código de salida coincide con
`triage`: 1 cuando ninguna ranura es `viable`. Como se compara cada
par, `--max-files` vale `100` por defecto en `report`. Las opciones
son las de `triage`: `--schema`, `--format text|json|html`, las
opciones de escaneo de directorios y `--config` (claves: las
comunes, `schema` y las de escaneo de directorios).

### `cloud-check`

Diagnostica un conflicto de guardado local frente a nube —por
ejemplo, cuando Steam Cloud pregunta qué copia conservar— sin
sincronizar nada:

```bash
godot-save-doctor cloud-check saves-local/ saves-cloud-download/ --schema schema.json
```

Ambos argumentos son carpetas o ambos son archivos únicos; mezclar,
repetir la misma carpeta o anidar una dentro de otra es un error de
uso (código de salida 2). El contenido se empareja por ruta relativa
y se inventaría **cada** archivo, incluidos guardados binarios,
capturas y sidecars de checksum (las entradas ocultas y
`.godot`/`.git`/`.hg`/`.svn` bajo la raíz se omiten como en el
escaneo de directorios; se aplican `--exclude`, `--include-hidden`,
`--max-files` —1000 pares por defecto— y `--max-total-mb`, y un
archivo de esquema/config dentro de una carpeta se excluye). Los
enlaces simbólicos se registran pero nunca se siguen.

Por par, el informe muestra presencia (`identical`, `differs`,
`local_only`, `cloud_only`), tamaño, hora de modificación, si el
contenido coincide por hash (los resúmenes se comparan internamente
y nunca se imprimen), estado de análisis, paso/fallo de esquema con
`--schema`, versión del guardado, estado de checksum y recuentos de
errores/avisos. Los archivos no compatibles se comparan por hash
pero no se analizan. Cuando ambos lados se analizan, se incluyen los
recuentos de rutas de clave cambiadas (local -> nube) y se advierte
qué sobrescribiría conservar cada lado: pérdida del archivo entero
en pares de un solo lado o no analizables; en caso contrario, el
número de rutas que solo existen en el otro lado más las que
difieren. Nunca se imprimen valores del guardado.

Cada par recibe además un juicio `safer_side` (`local`, `cloud`,
`either`, `unclear`) con sus razones, y un lado global cuando todo
conflicto se inclina igual. Es evidencia, no un veredicto: una copia
que se analiza sin errores (esquema/checksum incluidos) gana a una
más nueva pero corrupta, pero una versión mayor frente a una hora
más nueva, o un archivo que solo existe en un lado (pudo borrarse a
propósito), se informa como `unclear`. Las horas pueden desviarse
por diferencias de reloj entre máquinas. Las rutas que solo difieren
en mayúsculas se señalan, porque chocan en sistemas de archivos que
no las distinguen. Nada se sincroniza, sube, descarga, borra ni
modifica. El código de salida es 0 solo cuando cada par es idéntico
y ningún lado tiene errores (copias corruptas idénticas también dan
1); cualquier diferencia, archivo de un solo lado o error da 1. Las
opciones coinciden con `report`, incluidos
`--format text|json|html` y `--config`.

### `diff`

Compara dos archivos de guardado por ruta de clave, por ejemplo una
copia de seguridad contra el guardado actual:

```bash
godot-save-doctor diff save.json.bak save.json
```

La comparación es semántica: los espacios, comentarios, el orden de
las claves y la escritura de los números no son diferencias. Cada
cambio es `added`, `removed`, `changed` o `type_changed`, informado
en su ruta de clave (`player.hp`, `inventory[2]`); un subárbol
añadido o eliminado se pliega en una sola entrada en su raíz, con el
tamaño del contenedor. Los arrays se comparan por índice por
defecto (`--array-mode index`), así que insertar en el medio
desplaza las entradas siguientes. Con `--array-mode sequence`, los
elementos iguales se alinean en su sitio: una inserción o borrado
es una sola entrada `added`/`removed`, un bloque reemplazado empareja
sus elementos en orden y recurre (así un objeto modificado sigue
informando sus hojas cambiadas), y las rutas usan el índice nuevo
para añadidos/cambiados y el antiguo para borrados. Los arrays muy
grandes —más de 100.000 elementos en un lado, un producto de
tamaños antiguo×nuevo mayor que 1.000.000, o superado el presupuesto
total de trabajo sequence de 4.000.000— vuelven a la comparación
por índice solo para ese array y lo indican con una nota (línea
`note:` en texto; `notes` y `summary.sequence_fallbacks` en JSON),
nunca en silencio. Las huellas de elemento usadas para alinear son
internas y nunca se imprimen. `true` frente a `1` es un cambio de
tipo; `1` frente a `1.0` no es diferencia
salvo con `--strict-number-types`. Las secciones de ConfigFile se
alinean con los objetos JSON (`[player] hp=80` es `player.hp`), las
propiedades `.tres` conservan su prefijo `resource.` y los valores
Variant como `Vector2(12, 34)` se comparan argumento a argumento
(`player.position[1]`). Las secciones `[ext_resource]` y
`[sub_resource]` de `.tres` también se comparan, como
`ext_resource.<id>.<atributo>` y `sub_resource.<id>.<atributo>`
(atributos de cabecera como `type` y `path`, más las líneas de
propiedad de la sección; el propio `id` es el segmento de ruta, y
una sección sin `id` —aviso `GSD032`— se compara con una clave
posicional estilo `"#0"`). Es una vista solo para diff: los
esquemas de check, la inferencia de esquemas y migrate mantienen
el modelo solo `resource.`. Tenga en cuenta que Godot puede
renumerar los id de recurso al volver a guardar, así que un
archivo sin cambios puede mostrar una sección `removed` y otra
`added` (y un argumento de referencia cambiado, estilo
`resource.script[0]`); si ese ruido no le interesa, ignórelo con
`--ignore ext_resource --ignore sub_resource` (más la propiedad
de referencia, por ejemplo `--ignore resource.script`), o acótelo
por atributo, por ejemplo `--ignore 'ext_resource.*.path'`.

**Los valores no se imprimen por defecto**: solo rutas, tipos de
cambio y tipos (más tamaños de contenedor), así que un informe diff
puede compartirse como cualquier otro. `--show-values` es la opción
explícita que incluye los valores antiguos/nuevos (el texto trunca
cada valor a 200 caracteres; JSON los incluye completos, con Variant
y números no finitos codificados como `{"$variant": ...}` /
`{"$number": ...}`), y no puede activarse desde un archivo de
configuración. Los nombres de clave sí se imprimen, como en todos
los informes.

Opciones: `--format text|json` (por defecto `text`),
`--ignore PATH` (repetible; ignora esa ruta y su subárbol, `*`
coincide con un segmento — para marcas de tiempo y tiempo de juego;
el número ignorado siempre se informa), `--max-changes N` (límite
de visualización, por defecto `1000`, `0` muestra todo; el resumen
siempre cuenta todos los cambios), `--stat` (solo la línea de
resumen), `--exit-zero` (salir con 0 aunque haya diferencias),
`--input-format` para ambos archivos o `--input-format-old` /
`--input-format-new` por lado, `--array-mode index|sequence`
(por defecto `index`), y los comunes `--max-file-mb`,
`--project-root`, `--checksum` y `--config`. No se aceptan
directorios (código de salida 2). Si un archivo no se puede analizar,
se informan los hallazgos de ambos con `comparable: false` y código
de salida 1 (incluso con `--exit-zero`); las advertencias y las
sumas de comprobación no coincidentes se muestran pero no bloquean
la comparación. No se intenta detectar renombres: una clave
renombrada aparece como una eliminación más una adición.

### Escaneo de directorios

`check`, `triage` y `report` aceptan directorios como rutas posicionales y
los escanean recursivamente; se pueden mezclar archivos y
directorios, sin necesidad de una opción `--recursive`. `migrate`
sigue tomando un solo archivo. Los candidatos descubiertos son
archivos `.json`, `.cfg` y `.tres` y sus formas con sufijo de
copia (`save.json.bak`, `save.json.corrupt.bak`), sin distinguir
mayúsculas. Los archivos de suma de comprobación y los no
compatibles encontrados en un escaneo se omiten en silencio (un
archivo no compatible nombrado explícitamente sigue reportando
`GSD006`). Forzar `--input-format` reduce el descubrimiento a ese
formato. Los archivos de esquema, configuración y línea base
dentro de un directorio escaneado se excluyen automáticamente.
Las entradas ocultas, `.godot`/`.git`/`.hg`/`.svn` bajo la raíz,
los enlaces simbólicos bajo la raíz y los archivos no regulares se
omiten; `--include-hidden` incluye las entradas ocultas, y una
raíz oculta o `.godot` nombrada explícitamente se escanea tal
cual. `--exclude GLOB` (repetible) poda las coincidencias: un
patrón sin `/` coincide con nombres base a cualquier profundidad;
en caso contrario coincide con la ruta relativa al directorio
escaneado (por ejemplo `cache/**`); no se admiten patrones de
negación. El orden de descubrimiento es determinista, los
duplicados entre entradas solapadas se eliminan y los límites
abortan antes de analizar en vez de truncar: `--max-files` (por
defecto `10000` en `check`, `1000` en `triage`, `100` en `report`) y
`--max-total-mb` (por defecto `512`, solo archivos descubiertos).
Un directorio sin candidatos, un subdirectorio ilegible, más de
64 niveles de anidación o un ciclo de directorios es un error de
uso (código de salida 2) sin informe parcial. Los resúmenes JSON
añaden `directories_scanned`, `discovered_files` y
`skipped_symlinks`.

En `triage`, `--top N` limita cuántos candidatos se muestran
(por defecto `50` al escanear un directorio, ilimitado para
archivos nombrados; `--top 0` muestra todos). La recomendación y
el código de salida siempre usan todos los candidatos, y el
resumen JSON reporta `candidates_total`, `candidates_shown` y
`candidates_omitted`. Si guardados de distinto tipo comparten
carpeta se clasifican juntos; reduzca los candidatos con
`--schema` y `--exclude`. La recencia se puntúa respecto a todos
los candidatos.

### Archivos de suma de comprobación

Si una partida tiene un archivo de suma de comprobación junto a ella
(el nombre completo más `.sha256` o `.md5`, como `save.json.sha256`),
`check`, `migrate`, `triage`, `report` y `diff` lo verifican
automáticamente (`--checksum off` lo desactiva). `init-schema` e
`init-rules` también verifican los archivos de las muestras y
rechazan una muestra cuya suma no coincida, salvo con
`--checksum off`. Se aceptan líneas coreutils
(`<hex>  save.json`) y un resumen hex suelto, y el hash cubre los
bytes exactos en disco. Que no haya archivo no es un hallazgo, un
nombre con la extensión reemplazada como `save.sha256` se ignora, y
una copia de seguridad solo se verifica contra su propio archivo
(`save.json.bak.sha256`). Una discrepancia es un error (`GSD035`):
la partida puede estar corrupta o el archivo puede estar obsoleto
(por ejemplo tras una sincronización en la nube). Una suma de
comprobación prueba integridad, no autenticidad: quien edita la
partida también puede editar el archivo. Los resúmenes nunca se
imprimen. En `triage` la tabla de puntos no cambia, pero una
discrepancia bloquea el veredicto `viable` y desempata (coincide,
sin archivo, formato incorrecto, discrepancia). `migrate` solo
muestra los hallazgos de suma; nunca crea ni actualiza un archivo
de suma para el archivo del resultado.

### Supresión por línea base

Para fixtures de CI y partidas heredadas, `check` puede registrar los
hallazgos conocidos en un archivo de línea base y suprimir después
exactamente esos, de modo que solo fallen los hallazgos nuevos:

```bash
godot-save-doctor check save.json --schema schema.json --write-baseline baseline.json || true
godot-save-doctor check save.json --schema schema.json --baseline baseline.json
```

La clave de supresión es (ruta normalizada, código, key) como
multiconjunto: la línea y el mensaje se excluyen porque el contenido
de la partida cambia a menudo, y cada entrada suprime un hallazgo.
Las rutas bajo el directorio de trabajo se guardan relativas. Si la
gravedad de un hallazgo supera la registrada (por ejemplo, una
política de esquema pasa de advertencia a error), no se suprime y
reaparece. Las entradas que no coinciden con nada se informan una vez
como `GSD038` (info); regenere con `--baseline baseline.json
--write-baseline baseline.json` para eliminarlas. El recuento de
suprimidos siempre se muestra: en el resumen text/github, como
`summary.suppressed` más un arreglo `suppressed` por archivo en JSON,
como sección plegada en HTML (expandida al imprimir) y como
`suppressions` de SARIF (`external`/`accepted`).
`--write-baseline` escribe atómicamente, se niega a sobrescribir una
partida o esquema de entrada, y su código de salida sigue reflejando
los hallazgos activos (por eso `|| true` al generarla en CI). La línea
base solo contiene ruta, código, key y gravedad: nunca valores de la
partida, mensajes ni digests.

Advertencia: una línea base oculta los hallazgos que registra. Úsela
solo para fixtures de CI y problemas heredados conocidos; aplicar una
línea base a la partida real de un jugador puede ocultar corrupción
genuina, incluida una suma de comprobación no coincidente (`GSD035`)
cuyo archivo adjunto quizá no esté simplemente desactualizado.
`triage` y `migrate` no tienen línea base, así que los veredictos de
triage no se ven afectados.

### Informes HTML

`check --format html`, `triage --format html` y
`report --format html` imprimen un único
informe HTML autocontenido en la salida estándar; redirígelo a un
archivo para guardarlo o compartirlo:

```bash
godot-save-doctor check save.json save.json.bak --format html > report.html
godot-save-doctor triage save.json save.json.bak --format html > report.html
godot-save-doctor report saves/ --format html > report.html
```

El informe no tiene JavaScript ni recursos externos (solo CSS en
línea, con una Content-Security-Policy `default-src 'none'`), sigue
la preferencia de tema claro/oscuro del sistema, cabe en pantallas
estrechas sin desplazamiento horizontal y es apto para imprimir.
Nunca incluye valores del guardado ni resúmenes de suma de
comprobación. Las rutas se muestran tal como se dieron en la línea
de comandos, así que revísalas antes de compartir un informe.
`migrate` rechaza el formato `html` (código de salida 2), y `diff`
ni siquiera tiene la opción `html` (solo `text` y `json`), así que
pedirla es un error de uso (código de salida 2).

### Archivo de configuración

`check`, `migrate`, `triage`, `report` y `diff` aceptan `--config FILE`, un objeto
JSON con ajustes, para que los scripts de CI y de soporte no repitan
listas largas de opciones. Las opciones de la línea de comandos ganan sobre
los valores de configuración. Las rutas relativas de la configuración
se resuelven contra la carpeta del archivo de configuración, no contra
la carpeta de trabajo. Las claves desconocidas, las que no pertenecen
al comando y los tipos incorrectos son errores de uso (código 2). Las
acciones de escritura (`--output`, `--force`, `--write-baseline`),
`--show-values` de `diff` y las opciones `check --watch` son solo de línea de comandos y no pueden
fijarse en la configuración.

Claves: comunes `input_format`, `format`, `checksum`, `max_file_mb`,
`project_root`; `check` añade `schema`, `fail_on`, `baseline`;
`triage` y `report` añaden `schema`; `migrate` añade `rules`, `schema`, `to_version` (así `--rules`
puede omitirse si la configuración lo aporta); `diff` añade
`input_format_old`, `input_format_new`, `ignore` (lista de rutas),
`max_changes`, `stat`, `exit_zero`, `strict_number_types` y
`array_mode`. Los valores usan las
mismas opciones que la opción correspondiente. `init-config` imprime
una plantilla con las claves comunes o la escribe en una ruta sin
sobrescribir un archivo existente.

Claves de escaneo de directorios para `check`, `triage` y `report`:
`exclude` (lista de cadenas glob; un `--exclude` de CLI reemplaza
la lista de configuración), `include_hidden` (booleano),
`max_files` (entero positivo) y `max_total_mb` (número positivo);
`triage` añade `top` (entero, 0 o más).

### `init-schema` e `init-rules`, `init-config`

Imprimen una plantilla de esquema o de reglas de migración en la salida
estándar, o la escriben en la ruta indicada. La escritura se niega a
sobrescribir un archivo existente.

Con `--from FILE` (repetible), `init-schema` infiere en cambio un
borrador de esquema desde partidas de ejemplo correctas de un solo
formato (máximo 100 muestras, 64 MB en total; no se aceptan
directorios). La inferencia es solo estructural: tipos de raíz y de
campo, `required` para los campos presentes en todas las muestras,
`known_keys` de nivel superior, `unknown_keys` (`warn` por defecto)
y un campo de versión cuando exactamente un candidato conocido
(`version`, `save_version`, `meta.version`, `resource.version`, etc.)
está presente en todas las muestras; `--version-field` lo indica
explícitamente y `--no-version` desactiva la detección. Nunca se
infieren rangos, longitudes ni patrones, y los enums solo con el
opt-in explícito `--infer-enums`, así que por defecto los valores
observados no se copian (salvo el propio valor de versión).
`--infer-enums` necesita al menos 3 muestras e infiere un `enum`
solo para campos de texto con 2-8 valores distintos cortos tipo
identificador (una letra y luego letras, dígitos, `_` o `-`, máximo
32 caracteres); los campos cuyo último segmento de ruta nombra datos
de identidad o secretos (`name`, `id`, `token`, `secret`,
`password`, `email`, `path`, `url`, `locale`, `language`,
`player`, `user`, `account`, incluidas formas como `player_name` o
`userId`) se excluyen siempre, y nunca se infieren enums numéricos o
booleanos. Cuando se infieren enums, un aviso en el error estándar
indica cuántos campos copiaron valores observados al esquema (nunca
los valores); revísalos antes de compartir el esquema. Los elementos de un array solo reciben una especificación `items` inferida cuando su estructura es consistente en todos los elementos observados (tipos mezclados: ninguna); los elementos objeto infieren `fields` relativos, donde `required` significa presente en cada elemento. Los objetos con claves dinámicas (más de 64 hijos, o mayoría de claves
tipo identificador) se pliegan a su campo padre y sus claves nunca
se copian, pero reciben una especificación `values` inferida cuando
la estructura de cada valor del mapa observado es consistente
(tipos mezclados: ninguna), y las claves con punto se omiten porque
no caben en una ruta con puntos. Los valores
Variant se infieren como tipo `variant`, fijando el nombre del
constructor (por ejemplo `"variant": "Vector2"`) cuando todas las
muestras usan el mismo y dejándolo sin nombre cuando los
constructores difieren; un campo que es Variant en unas muestras y
un valor normal en otras se amplía a `any`. Las muestras con errores o avisos
(incluida una suma de verificación que no coincide, salvo con
`--checksum off`) y los formatos mezclados se rechazan con código 2;
el esquema inferido se autovalida contra cada muestra antes de
escribir nada, y la salida no puede ser un archivo existente ni una
de las muestras. Trata el resultado como un borrador: revisa los
`required` (una sola muestra marca todo como required) y añade
rangos según las reglas de tu juego.

Con `--from-diff OLD NEW` (repetible para pares del mismo paso de
versión), `init-rules` infiere en cambio un borrador de reglas de
migración desde pares de guardados antiguo/nuevo correctos de un
solo formato. Solo los cambios estructurales se convierten en
operaciones: un `rename` solo con reglas estrictas (mismo padre y
categoría de tipo, valores iguales y correspondencia única en un
par, o la misma correspondencia eliminado/añadido en todos los
pares), las hojas añadidas como `set_default` con un marcador null
para completar durante la revisión (los valores observados solo se
copian con el opt-in explícito `--copy-values`, que avisa de
cuántos copió), las rutas eliminadas como `remove`, y un cambio de
tipo como `coerce` solo cuando convertir el valor antiguo reproduce
el nuevo. Los cambios del mismo tipo se tratan como datos de juego
y se ignoran; nunca se infieren `set` ni `clamp`. Los cambios bajo
índices de array, claves con punto y secciones ext/sub de `.tres`
se excluyen y se cuentan en el error estándar, igual que los
candidatos rename/coerce no adoptados. El paso de versión se
detecta como en la inferencia de esquema (`--version-field` /
`--no-version` lo ajustan); versiones invertidas, pasos mezclados,
muestras sucias y formatos mezclados se rechazan con código 2. El
resultado se autovalida contra cada guardado antiguo y se marca
`"draft": true`: `migrate` rechaza las reglas en borrador con
código 2 (no hay opción para saltarlo), así que revisa cada
operación, completa los marcadores y elimina el campo draft antes
de confiar en ellas. Es un borrador para revisar, no una migración
automática.

### `completion`

Imprime un script de completado de shell para `bash`, `zsh` o `fish`,
por ejemplo `godot-save-doctor completion bash`. En bash, guarda la
salida donde la carga bash-completion o cárgala directamente. En zsh,
guárdala como `_godot-save-doctor` en un directorio de `fpath` antes de
ejecutar `compinit`, o cárgala después de `compinit`. En fish, guárdala
como `~/.config/fish/completions/godot-save-doctor.fish`. En bash y zsh,
las opciones con valores a elegir también se completan con signo igual
(por ejemplo `--format=json`), y las opciones numéricas o de patrón no
sugieren nombres de archivo.

### Códigos de salida

| Código | Significado |
| --- | --- |
| 0 | Sin hallazgos en o por encima de la severidad `--fail-on` (en `triage`/`report`: al menos un candidato/ranura `viable`; en `diff`: sin diferencias, o con diferencias si se usa `--exit-zero`; en `check --watch`: detenido con Ctrl-C) |
| 1 | Hallazgos en o por encima de la severidad `--fail-on`; en `triage`/`report`, ningún candidato/ranura `viable`; en `migrate`, versión no coincidente, fallo de una operación de migración (`GSD027`) o interrupción por validación de esquema antes de escribir; en `diff`, diferencias o un archivo que no se pudo analizar |
| 2 | Error de uso o de E/S, incluido un archivo de entrada inexistente |

## Qué comprueba

Los guardados JSON escritos con `JSON.from_native()` de Godot 4.4+ se reconocen cuando la raíz del documento es un envoltorio `{"type": ..., "args": [...]}`: los envoltorios Dictionary/Array se convierten en objetos/arrays, los envoltorios Variant (por ejemplo `Vector2`) se validan en número y tipo de argumentos y participan en las comprobaciones de esquema `variant` y en `diff` como valores Variant, las cadenas con prefijo `s:` pierden el prefijo y las claves de diccionario no textuales aparecen como su texto de constructor. Los envoltorios mal formados son errores `GSD042` y los objetos nunca se instancian. El JSON normal que solo tiene campos `type`/`args` no se reescribe, y `migrate --output` vuelve a codificar la forma de envoltorio.

Los guardados `FileAccess.store_var` de Godot 4 se comprueban
estructuralmente con `check --input-format store-var`: se decodifica
el paquete Variant de cada marco con prefijo de longitud
(Dictionary/Array se convierten en objetos/arrays, los valores
matemáticos y packed en valores Variant para el esquema, varios
marcos se decodifican como lista), las longitudes y conteos
declarados se verifican contra los bytes presentes, el anidamiento
se limita a 100 niveles y los valores guardados nunca se imprimen
(las claves de diccionario no textuales aparecen como marcadores
solo de tipo). Los marcos o paquetes mal formados son errores
`GSD043`. El contenido Object/Callable/Signal/RID se reporta como
`GSD044` (advertencia): los objetos nunca se instancian y las
identidades, nombres de clase y rutas de script se descartan sin
leerse. No se leen paquetes de Godot 3, paquetes `var_to_bytes` sin
el prefijo de longitud de `store_var`, ni envoltorios cifrados o
comprimidos. Otros comandos aún no aceptan `store-var`.

Los hallazgos llevan un código de comprobación (`GSD001`–`GSD044`,
tabla siguiente; en 0.5.1 la tabla aún puede cambiar) y una severidad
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
| `GSD033` | error | propiedad fuera de toda sección, o bajo la cabecera `[gd_resource]`/`[ext_resource]` (esas cabeceras no tienen cuerpo de propiedades) |
| `GSD034` | warning | referencia ExtResource/SubResource desconocida |
| `GSD035` | error | discrepancia con el archivo de suma (la partida puede estar corrupta o el archivo de suma puede estar obsoleto) |
| `GSD036` | warning | archivo de suma con formato incorrecto; no verificado |
| `GSD037` | warning | archivo de suma ilegible o demasiado grande; no verificado |
| `GSD038` | info | entradas de línea base obsoletas sin hallazgo coincidente; regenere la línea base |
| `GSD039` | warning | discrepancia entre el formato `.tres` y el estilo de id (p. ej. id de texto o `uid` en `format=2`, id entero en `format=3`) |
| `GSD040` | error | cabecera `.res` dañada (magic incorrecto, truncada, longitud de cadena implausible o aritmética de tamaños `RSCC` incorrecta) |
| `GSD041` | warning | cabecera `.res` fuera del rango conocido (motor/formato binario más nuevo o flags de cabecera desconocidos) |
| `GSD042` | error | envoltorio `JSON.from_native` mal formado (tipo desconocido, número/tipo de argumentos incorrecto, args de Dictionary impares) |
| `GSD043` | error | marco `store_var` / paquete Variant mal formado (truncado, tipo/flags desconocidos, conteo que supera el marco, clave de Dictionary duplicada) |
| `GSD044` | warning | contenido de identidad/objeto en `store_var`; no se instancia ni se inspecciona, identidades no reportadas |

Con `--format json`, el informe es un único objeto JSON:
`{tool, version, command, files: [{path, format, ok,
checksum: {status, sidecars: [{file, algorithm, status}]},
findings: [{code, severity, message, line?, key?}], suppressed: [...],
binary_resource?: {container, header_ok, ...},
store_var?: {frames, root_types, values, packed_elements,
identity_values}}],
summary: {files, errors, warnings, infos, suppressed}}`.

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
    "player.position": {"type": "variant", "variant": "Vector2"},
    "mode": {"type": "string", "enum": ["story", "hard"]},
    "inventory": {"type": "array", "min_items": 0,
                  "items": {"type": "object",
                            "fields": {
                              "id": {"type": "string"},
                              "count": {"type": "integer", "min": 1,
                                        "required": false}},
                            "unknown_keys": "warn",
                            "known_keys": ["id", "count"]}},
    "slots": {"type": "object",
              "values": {"type": "object",
                         "fields": {
                           "count": {"type": "integer", "min": 0}}}}
  },
  "unknown_keys": "warn",
  "known_keys": ["version", "player", "mode", "inventory", "slots"]
}
```

- `root_type` es el tipo esperado del valor de nivel superior del
  guardado (normalmente `object`); usa los mismos nombres de tipo
  enumerados abajo.
- Las rutas de campo usan notación con puntos. En guardados ConfigFile
  la ruta es `section.key`; en guardados `.tres` es
  `resource.<propiedad>`.
- Los tipos son `string`, `number`, `integer`, `boolean`, `array`,
  `object`, `null`, `any` y `variant`. Un booleano no se acepta como
  número. `variant` coincide con valores de constructor Variant de
  Godot como `Vector2(12, 34)` en guardados ConfigFile y `.tres`,
  incluidas las referencias `ExtResource(...)` y `SubResource(...)`;
  añade `"variant": "Vector2"` para exigir un constructor u omite el
  nombre para aceptar cualquier valor Variant. Por compatibilidad,
  `object` sigue aceptando valores Variant, como antes de que
  existiera el tipo `variant`.
- `version` nombra el campo que contiene la versión del formato de
  guardado. Usa `expected` para un valor exacto o `min`/`max` para
  aceptar un rango de versiones; un valor fuera se reporta.
- Cada entrada de `fields` es obligatoria por defecto (`required` vale
  `true` por defecto); usa `"required": false` para campos opcionales.
- Restricciones de campo: los números aceptan `min`/`max`; las cadenas,
  `min_length`/`max_length` y `pattern` (una expresión regular que el
  valor debe cumplir); las listas, `min_items`/`max_items`; cualquier
  campo puede usar `enum`. Un `pattern` tiene un máximo de 512
  caracteres y límites de repetición de hasta 10000, y las formas
  propensas a un retroceso catastrófico (cuantificadores anidados
  como `(a+)+`, alternancias cuantificadas ambiguas como
  `(a|aa)+`) se rechazan como error de uso del esquema (código de
  salida 2) en lugar de ejecutarse. Una cadena de más de 10000
  caracteres no se compara con `pattern` (para acotar el tiempo
  de coincidencia); en su lugar se informa como un error
  `GSD022` que indica que el patrón no se comprobó, así un valor
  demasiado largo no puede eludir la restricción en silencio.
- `unknown_keys` acepta `"warn"` (advertencia), `"error"` o `"ignore"`
  (el valor por defecto si se omite). Junto con `known_keys` reporta las
  claves de nivel superior que no están en la lista conocida.
- Un campo `array` puede llevar una subespecificación `items` que
  se comprueba contra cada elemento; usa los mismos tipos y
  restricciones que un campo. Los elementos objeto llevan `fields`
  relativos (cada uno con su `required`, por defecto `true`) más
  `unknown_keys` / `known_keys` con el mismo significado que en el
  nivel superior, y los arrays anidados anidan `items` de nuevo.
  Un esquema cuyo `root_type` es `array` puede llevar un `items`
  de nivel superior para los elementos raíz. Las infracciones usan
  rutas de elemento como `inventory[2].id`. `items` requiere el
  tipo `array` y `fields` requiere el tipo `object`; cualquier
  otra combinación, y anidar más de 32 niveles, es un error de uso
  del esquema (código de salida 2).
- Un campo `object` puede llevar una subespecificación `values`
  que se comprueba contra cada valor de un mapa de claves
  dinámicas, con los mismos tipos y restricciones que un campo:
  las restricciones escalares, los `fields` de objeto y los
  `items`/`values` anidados se aplican recursivamente. Un esquema
  cuyo `root_type` es `object` puede llevar un `values` de nivel
  superior para el mapa raíz. Las infracciones usan rutas como
  `slots.alpha.count` (las claves que no caben en una ruta con
  puntos se citan: `slots["a.b"].count`), los hallazgos de un mapa
  se limitan a 1000 con una nota de omisión y los valores nunca
  se imprimen. La entrada de versión dentro de un mapa está
  exenta de su especificación `values`. `values` requiere el tipo
  `object`; cualquier otra combinación, y anidar más de 32
  niveles, es un error de uso del esquema (código de salida 2).

Ejecuta `godot-save-doctor init-schema` para obtener una plantilla
inicial. El repositorio incluye un ejemplo de `items`/`values`:
`example/schema_items_values.json` comprueba `example/save_slots.json`
(elementos del inventario y un mapa de ranuras con claves dinámicas).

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
Las reglas marcadas `"draft": true` (borradores inferidos) son
rechazadas por `migrate` hasta revisarlas y eliminar el campo.
`example/rules_draft.json` es un borrador inferido de ejemplo,
generado desde `example/save_v1.json` y `example/save_v2.json`.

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

### GitHub Action (`action.yml`)

La raíz del repositorio también incluye una GitHub Action compuesta
(composite) que ejecuta `check --format github` por ti:

```yaml
- uses: sik8h/godot-save-doctor@main
  with:
    paths: saves/ example/save_v2.json
    schema: example/schema.json
```

| Entrada | Significado |
| --- | --- |
| `paths` | Obligatoria. Rutas de archivos de guardado y/o directorios a comprobar, separadas por espacios; los directorios se escanean recursivamente. Los patrones glob no se expanden y aquí no se admiten rutas con espacios |
| `schema` | Opcional. Ruta a un archivo JSON de esquema |
| `fail-on` | Opcional: `error`, `warning` o `never`. Déjala vacía para usar el valor del archivo de configuración o el predeterminado de la herramienta (`error`) |
| `baseline` | Opcional. Ruta a un archivo JSON de línea base; los hallazgos registrados se suprimen y se cuentan en el resumen |
| `config` | Opcional. Ruta a un archivo JSON de configuración; las entradas anteriores tienen prioridad sobre sus valores |

Las entradas se pasan por variables de entorno, nunca se interpolan
en el script de shell, y cada entrada de `paths` se entrega a la
herramienta tras un separador `--`, de modo que una ruta que parece
una opción (por ejemplo `--fail-on`) se trata como ruta de archivo
y no puede debilitar la comprobación ni escribir archivos. Aun así,
no pases texto no confiable (como el título de un PR) a estas
entradas.

### pre-commit

También se ofrece un hook de pre-commit:

```yaml
- repo: https://github.com/sik8h/godot-save-doctor
  rev: main
  hooks:
    - id: godot-save-doctor
      args: [--schema, schema.json, --fail-on, warning]
      files: ^saves/
```

Las opciones extra de `check` van en `args`. Por defecto coincide con todos los archivos `.json`, `.cfg` y `.tres` (incluidos sufijos de copia, sin distinguir mayúsculas), así que acótalo con `files:` a tus fixtures de guardado; un JSON ajeno como un tsconfig con comentarios, si no se acota, se reportaría como corrupto. Ten en cuenta el compromiso: para que `args` siga siendo usable, no se puede poner un separador `--` antes de los nombres que pre-commit añade, así que un archivo confirmado (committed) cuyo nombre parece una opción (por ejemplo `--config=evil.json`) se interpretaría como opción. No uses este hook con nombres no confiables; para contenido de pull requests usa la GitHub Action anterior, que sí usa `--`.

## Limitaciones

- Formatos de texto (JSON, ConfigFile `.cfg`, `.tres`), más marcos
  `store_var` de Godot 4 solo en `check`. Otros guardados binarios
  (`.res`, paquetes Variant binarios de Godot 3, guardados cifrados o
  comprimidos) se reportan como no soportados; no se analizan ni
  se convierten. En un `.res` nombrado explícitamente solo se
  ejecuta el diagnóstico acotado de cabecera descrito arriba; una
  cabecera sana no significa que el cuerpo esté intacto.
- `triage` ordena candidatos; no repara un archivo dañado ni fusiona
  datos de varios archivos.
- Los archivos de esquema y reglas describen la estructura de guardado
  de tu juego. `init-schema --from` puede inferir un borrador de
  esquema desde guardados de muestra correctos (revísalo antes de
  usarlo), e `init-rules --from-diff` puede inferir un borrador de reglas
  de migración desde pares antiguo/nuevo (marcado
  `"draft": true` y rechazado por `migrate` hasta revisarlo).
- Un archivo que supera todas las comprobaciones puede seguir siendo
  semánticamente incorrecto para tu juego (por ejemplo, un número válido
  en un estado de juego imposible). El esquema reduce este riesgo, pero
  no lo elimina.
- En Windows, las rutas que superan el límite clásico de 260
  caracteres pueden no abrirse si el soporte de rutas largas no
  está activado para Python; acorta la ruta o actívalo si una
  carpeta de guardado profunda da un error de uso. La salida de
  la migración siempre usa saltos de línea LF, aunque el `.tres`
  original (o JSON/ConfigFile) usara CRLF.
- Aún no verificado en una máquina Windows real.

## Licencia

MIT. Consulta [LICENSE](https://github.com/sik8h/godot-save-doctor/blob/main/LICENSE).
