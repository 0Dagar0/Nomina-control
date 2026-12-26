# MANUAL DE USUARIO
## Sistema de Control Horario y Nómina — Huevos El Granjero

**Versión del manual:** 1.13  
**Versión del sistema:** 0.18.0  
**Fecha:** 26 de diciembre de 2026  
**Dirigido a:** Personal nuevo, cuentas de Usuarios y Administrador

> Documento de uso interno. Léalo completo antes de operar el sistema.

## Índice

| N.° | Sección | Contenido |
|---|---|---|
| 1 | Introducción y alcance | Para qué sirve el sistema y a quién está dirigido. |
| 2 | Puesta en marcha | Cómo iniciar la aplicación y requisitos básicos. |
| 3 | Navegación general | Descripción de las pestañas y su uso. |
| 4 | Empleados y grupos de nómina | Creación, edición, bajas y grupo planta/prueba. |
| 5 | Asistencia, permisos y novedades | Registro diario, soportes y revisión de novedades. |
| 6 | Reglas de nómina | Sueldos, aportes, descuentos y tipos de novedad. |
| 7 | Nómina de planta | Resumen quincenal, revisión y exportaciones. |
| 8 | Nómina de periodo de prueba | Pago semanal de 7 días y control de pagos. |
| 9 | Pase a planta | Promoción manual y efectos del cambio. |
| 10 | Cierre de quincena | Requisitos y reclasificación de Remunerado sin soporte. |
| 11 | Exportaciones y comprobantes | CSV, Excel, PDF, ZIP e índice de soportes. |
| 12 | Normas de uso y seguridad | Responsabilidades, respaldos y protección de datos. |
| 13 | Solución de problemas | Casos frecuentes y cómo resolverlos. |
| 14 | Glosario | Términos usados en el sistema. |
| 15 | Anexo A: valores vigentes | Tabla completa de valores y fórmulas. |
| 16 | Anexo B: flujo rápido | Listas de chequeo diaria, semanal y quincenal. |
| 17 | Anexo C: primer ingreso y cuentas | Roles, contraseñas y recuperación de acceso. |

## 1. Introducción y alcance

Este manual explica el uso diario del Sistema de Control Horario y Nómina de Huevos El Granjero. Está dirigido al personal nuevo que registrará asistencia, novedades, pagos y reportes.

El sistema controla dos grupos de nómina: Planta y Periodo de prueba. Permite registrar empleados, asistencia, permisos, vacaciones, incapacidades, sanciones, bonos y pagos semanales de prueba; también genera reportes en CSV, Excel, PDF y ZIP.

Alcance: el manual describe la operación del programa. Las decisiones laborales, contables, fiscales y legales deben ser validadas por la administración y el asesor correspondiente.

### 1.1 Antes de empezar

- Use siempre la carpeta oficial del programa.
- No abra ni modifique directamente la base de datos `control_horario.db`.
- Haga una copia de seguridad antes de actualizar el programa o la base.
- Registre las novedades el mismo día o antes del cierre de la quincena.
- Adjunte los soportes antes de cerrar la quincena.

## 2. Puesta en marcha

### 2.1 Iniciar la aplicación

**En producción:** abra en el navegador `https://nomina-granjero.duckdns.org/`. Debe aparecer la pantalla de inicio de sesión. Escriba su usuario y contraseña y pulse **Entrar**. Los empleados no entran por esta pantalla: usan el portal móvil `/empleado` con cédula y PIN.

**En local (para pruebas):** dentro de la carpeta `programa`, ejecute `run.bat`. Se abrirá una ventana de servidor y el navegador con la aplicación. No cierre la ventana negra mientras esté trabajando. Si la aplicación no abre sola, escriba en el navegador la dirección que muestre la ventana del servidor, normalmente `http://127.0.0.1:8000`.

Después de una actualización, pulse Ctrl+F5 para recargar sin caché. Si una pestaña no muestra los últimos cambios, use el botón Actualizar de esa pestaña y luego Ctrl+F5.

### 2.2 Requisitos

- Windows y un navegador actualizado (Edge, Chrome o similar).
- Permisos de lectura y escritura en la carpeta del programa.
- La carpeta de comprobantes debe estar disponible si se van a adjuntar soportes.
- No se requiere internet para usar la aplicación local.

## 3. Navegación general

La barra superior contiene las pestañas de trabajo. Cada pestaña tiene una función específica:

| Pestaña | Uso principal |
|---|---|
| Inicio | Resumen general, indicadores y accesos rápidos. |
| Empleados | Crear, editar, activar o desactivar empleados y gestionar sus accesos. |
| Asistencia y llegada | Registrar entrada, salida, comida, novedad y puntualidad del día; resumen del personal, autoguardado y resumen mensual de cumplimiento con detalle diario. |
| Marcación QR y alertas | Configurar sedes, radio permitido, ver marcas del día y alertas de ubicación. |
| Novedades | Revisar novedades, soportes y descuentos por quincena o mes. |
| Permisos | Registrar permisos por rango de fechas, editar novedades y subir soportes. |
| Bonos y cumplimiento | Ranking de puntualidad, postulación del top 5 y bonos individuales. |
| Descuentos | Registrar descuentos manuales por motivo (préstamos, rotura, compras, vales u otro). |
| Nómina - Planta | Resumen quincenal, exportaciones, cierre y **Valores de nómina por año** (planta y periodo de prueba). |
| Nómina - Periodo de prueba | Resumen, pago semanal, pagos y pase a planta. |
| Domingos y festivos | Cargar, agregar o quitar festivos de Colombia y registrar domingos o festivos trabajados con pago adicional. |
| Historial | Auditoría de cambios y eventos, con el usuario que los realizó. |

En la cabecera están los botones **Cambiar contraseña** y **Cerrar sesión**. El nombre y el rol visible aparecen junto al reloj.

También puede abrir una pestaña directamente con el hash de la dirección, por ejemplo `/#reports` o `/#payroll`.

En **Inicio**, el botón **Actualizar resumen** recalcula las cifras del mes y **Ir a Asistencia y llegada** abre esa pestaña. Los botones **Ver nómina planta** y **Ver nómina prueba** llevan a sus respectivas nóminas.

### 3.1 Roles y nombres visibles

| Rol visible en pantalla | Rol interno | Qué puede hacer |
|---|---|---|
| Administrador | superadmin | Todas las funciones: crear, bloquear y desbloquear cuentas de administración; restablecer la contraseña de cualquier cuenta (incluidas las de otros Administradores); registrar o corregir horas de entrada y salida; y el resto de la operación. |
| Usuarios | administrador | Gestionar empleados, asistencia, permisos, novedades, bonos, descuentos, nómina, exportaciones, accesos de empleados y sedes de marcación. No puede crear ni bloquear cuentas de administración ni restablecer contraseñas ajenas. |
| Empleado | empleado | Entrar al portal móvil `/empleado` con su cédula y PIN, cambiar su PIN y marcar asistencia con el QR de la estación. |

Solo el **Administrador** puede restablecer contraseñas y administrar las cuentas de administración. En pantalla no se muestra la palabra «superadministrador»: ese rango se llama **Administrador**.

### 3.2 Cuentas de administración (solo Administrador)

En la pestaña **Empleados** aparece la tarjeta **Cuentas de administración**. Allí el Administrador puede:

- **Crear cuenta:** usuario, nombre visible, rol (Administrador o Usuarios) y contraseña. Si deja la contraseña vacía o con el valor por defecto, se asigna **12345678**.
- **Bloquear / desbloquear:** una cuenta bloqueada no puede iniciar sesión. No puede bloquear su propia cuenta.
- **Restablecer clave:** botón **Restablecer clave** en cualquier cuenta, incluida la de otro Administrador. Se abre un modal con la contraseña por defecto **12345678** (editable, mínimo 8 caracteres). Al restablecer se cierran todas las sesiones abiertas de esa cuenta, se desbloquea y el usuario entra con la nueva clave. Si restablece su propia cuenta, deberá iniciar sesión de nuevo.

Todas las acciones sobre cuentas quedan registradas en **Historial**.

### 3.3 Contraseña y PIN

- **Contraseña de administración:** por defecto **12345678**, mínimo 8 caracteres. Cada persona puede cambiarla con **Cambiar contraseña** (pide la actual, la nueva y su repetición; cierra las demás sesiones).
- **PIN de empleado:** es de 4 dígitos. El inicial es **0000** y debe cambiarse en el primer ingreso desde el celular; con `0000` no se puede marcar. El PIN personal nunca se muestra. Tras 5 intentos fallidos la cuenta se bloquea y la administración debe desbloquearla o restablecer el PIN a `0000`.

## 4. Empleados y grupos de nómina

### 4.1 Crear un empleado

Vaya a Empleados, complete el formulario y guarde. El cargo seleccionado define automáticamente el grupo, el sueldo diario y el auxilio. En planta puede elegir la jornada de 8 o 12 horas; en periodo de prueba la jornada es de 12 horas. No es necesario elegir el grupo por separado.

| Cargo seleccionado | Grupo | Pago diario | Auxilio |
|---|---|---|---|
| Auxiliar de Bodega | Planta | $58.363,50 | $249.095/mes |
| Conductor | Planta | $58.363,50 | $249.095/mes |
| Auxiliar de bodega en periodo de prueba | Prueba | $70.000,00 | No |
| Conductor en periodo de prueba | Prueba | $80.000,00 | No |

Importante: el nombre del cargo debe seleccionarse exactamente del desplegable. Un texto libre distinto se tratará como planta.

En el formulario también puede registrar los datos de seguridad social del empleado: **EPS** y **Fondo de pensiones**. Son textos libres opcionales de máximo 80 caracteres; si los deja vacíos aparecen como guion (`-`) en la tabla y en el PDF resumen. La tabla de Empleados tiene columnas amplias para EPS y Fondo de pensiones, y al desplazarse hacia la derecha la columna **Acciones** permanece fija.

### 4.2 Editar, desactivar y reactivar

En la columna **Acciones** de la tabla de Empleados (fija a la derecha al desplazar la tabla) cada fila tiene un botón **⋮** (tres puntos). Al pulsarlo se abre un menú con:

- **Editar:** abre el formulario del empleado. Si cambia el cargo, se actualiza el grupo y el pago según el nuevo cargo. En planta también puede cambiar la jornada entre 8 y 12 horas, la EPS y el fondo de pensiones.
- **Acceso:** abre el modal de gestión del acceso del empleado al portal móvil (ver sección 5.5).
- **Dar de baja:** aparece cuando el empleado está Activo. No elimina al empleado; lo marca como Inactivo, conserva su historial y cierra su acceso. Abre un modal con:
  - **Motivo de la baja:** Retiro voluntario, Terminación de contrato, Despido u Otro (si elige Otro, escriba el motivo).
  - **Fecha de baja:** editable; por defecto es el día actual y no permite fechas futuras. Puede registrar una fecha anterior si la novedad se reporta después (por ejemplo, la persona renunció el viernes y se registra el lunes con fecha del viernes).
  - Al confirmar, el empleado queda **Inactivo** y la fecha y el motivo se usan para la novedad de Renuncia o Baja en Novedades.
- **Reactivar:** aparece cuando el empleado está Inactivo; vuelve a ponerlo Activo para que aparezca en los procesos.

El menú se cierra al elegir una opción, al hacer clic fuera o con la tecla **Escape**. La baja o renuncia aparece automáticamente en Novedades como Renuncia o Baja, en la quincena de la fecha de retiro. Los cambios quedan registrados en Historial.

## 5. Asistencia, permisos y novedades

### 5.1 Registrar asistencia y llegada

- Seleccione la fecha en Asistencia y llegada. Puede consultar días anteriores cambiando la fecha.
- La tabla tiene arriba los **pendientes por registrar** (en orden alfabético) y abajo los **ya registrados** (ordenados por la hora de registro). La cabecera muestra el contador **Pendientes** y el **Resumen del personal del día**: pendientes, ya registrados, con novedad, descanso/festivo y horas trabajadas.
- Registre entrada, salida, comida (minutos de comida individual del empleado; puede ajustarla para ese día) y la entrada programada (07:00 por omisión).
- Elija el tipo de novedad: Ninguna, Remunerado, Permiso no remunerado, Falta injustificada, Vacaciones, Incapacidad, Retardo, Salida anticipada, Descanso/Festivo o Suspensión.
- Adjunte el soporte cuando la novedad lo requiera (se hace con **Editar**, que abre el formulario completo).
- Las cinco tarjetas del **Resumen del personal del día** son clicables: al hacer clic en **Pendientes por registrar**, **Ya registrados**, **Con novedad**, **Descanso / festivo** u **Horas trabajadas** se abre un detalle con los empleados que forman ese grupo. Los contadores son del día seleccionado; el acumulado del mes está en **Resumen mensual de cumplimiento** (sección 5.8).
- **Autoguardado:** al cambiar de campo o salir de un campo con datos, la fila se guarda sola. En la fila aparece **Guardando…**, luego **Guardado** o, si falla la conexión, **Error, reintentando** (reintenta automáticamente). Solo se guardan las filas que tienen datos. No hay botones de guardado masivo; los modales conservan **Guardar cambios**.
- La tabla se refresca sola cada 30 segundos (sin pisar un campo que estés editando ni filas con cambios pendientes). Si sales de la página con filas sin guardar, el navegador pide confirmación.
- La misma tabla calcula minutos tarde y resultado: ✅ Cumple, ⚠️ Medio o ❌ No cumple. Cada fila con registro guardado muestra los botones **Editar** y **Eliminar**.
- **Conductores:** tienen la casilla **Inició jornada**, que guarda la hora de inicio (la hora se muestra en la fila como **Inicio: HH:MM**) y cuenta para el cumplimiento mensual. El almuerzo y la salida final que registran en el portal o la estación son solo informativos: no descuentan ni calculan horas. Una novedad de día completo (permiso, sanción, vacaciones, incapacidad, etc.) reemplaza el inicio de jornada.

La tolerancia de llegada se define en la parte superior (**15 minutos por omisión**). Si un permiso autoriza otra hora, registre la entrada programada en Permisos; la fila mostrará la hora autorizada.

Si la fecha es un **festivo no laborado** se muestra un aviso; cualquier acción sobre ese día pide confirmación antes de continuar.

**Faltas automáticas y estación caída:** el vigilante revisa cada 5 minutos y genera **Falta injustificada Automática** cuando pasan 3 horas desde la entrada programada sin marca ni novedad. Solo aplica en días laborales de la ficha (**L-S** o **L-V**), nunca domingos, festivos ni días anteriores al ingreso; un empleado **L-V** no recibe falta automática los sábados. Si el empleado marca entrada después, la falta automática se reemplaza automáticamente por **normal** (si llegó dentro de la tolerancia) o **Retardo** con su descuento. Si la estación QR no estuvo disponible y el vigilante generó faltas que no corresponden, pulsa **Quitar faltas automáticas del día**: elimina solo las faltas automáticas sin marcas de la fecha seleccionada, no toca marcas ni otros registros y el vigilante no las vuelve a generar para ese día. Si una falta automática se elimina o corrige a mano, tampoco se regenera.

### 5.2 Permisos por rango

Use Permisos para registrar varios días con un mismo soporte. Puede indicar la entrada programada y una observación. El permiso descuenta los días solicitados según el tipo de novedad.

Para guardar, pulse Registrar novedad. Antes de registrar aparece un cuadro de confirmación con el empleado, el tipo de novedad, las fechas, los días, las horas (si aplica), el soporte y la observación. Revise los datos y pulse Sí, registrar; si algo está mal, pulse Cancelar.

Cuando el tipo sea Retardo o Salida anticipada aparecen dos campos: Horas de retardo (documenta el hecho) y Horas a descontar (lo que realmente se resta del neto). Las horas a descontar se llenan solas al escribir el retardo, pero pueden ajustarse a menos por tolerancia o autorización. La tarifa es el sueldo diario ÷ jornada: $4.863,63/h con 12 h y $7.295,44/h con 8 h en planta.

| Campo | Uso |
|---|---|
| Horas de retardo | Tiempo que llegó tarde. Queda documentado en la observación. |
| Horas a descontar | Horas que se restan del neto. Si se deja en 0, el retardo queda registrado sin descuento. |
| Entrada programada | Hora autorizada de llegada; se usa en el control de llegada. |

Los permisos solo se programan en días laborales: el calendario marca como omitidos los domingos, los días no laborales según la jornada del empleado y los **festivos** registrados. Si eliges un festivo o un rango que lo incluye, la app avisa y solo continúa si confirmas. Si un festivo cae dentro de vacaciones o permisos ya programados, aparece un aviso de conflicto y, tras confirmar, se quitan las filas de ese día (vacaciones o faltas automáticas) para que se comporte como domingo. Las faltas automáticas nunca se generan en festivo.

### 5.3 Revisar Novedades

En Novedades seleccione el mes y la quincena (1–15 o 16–fin de mes). Pulse Actualizar después de cualquier cambio. La pestaña muestra:

- Total de novedades y empleados con novedad.
- Estado del soporte: Con anexo, Falta anexo, Registrado o Sin novedad.
- Descuento por novedad y detalle por fecha.
- Enlace para abrir el comprobante cuando existe.
- Filtro para incluir filas sin novedad.
- Renuncias y bajas: aparecen como Renuncia o Baja en la fecha de retiro registrada en Empleados, con estado Registrado y sin descuento.

Las **tarjetas KPI** de Novedades son clicables: **Novedades registradas**, **Con anexo**, **Faltan anexo**, **Empleados con novedad** y **Descuento total** abren un modal con el detalle que suma ese total (por ejemplo, los empleados con al menos una novedad o los descuentos que suman el total). Las filas «Sin novedad», aunque se incluyan en la tabla con el filtro correspondiente, no se suman en esas tarjetas.

En la tabla **Validación por empleado** la columna **Horas desc.** suma las horas descontadas del periodo (por ejemplo, las 2 horas de un retardo) y el botón **Ver detalle** abre las novedades de ese empleado (fecha, tipo, horas descontadas, días descontados, valor, anexo, estado y observación).

La columna **Editado por** (en «Detalle de novedades» y en «Novedades registradas» de Permisos) muestra el usuario y la fecha/hora de la última edición manual del registro. Las marcas automáticas (como el inicio de jornada de un conductor o las faltas automáticas) no cuentan como edición manual; cuando el dato existe en el historial, se recupera de allí. Las filas que solo generó el sistema muestran **Sistema (automática)** y los registros antiguos sin ese dato muestran **Sin edición manual**.

Renuncias y bajas: se registran en Empleados con el botón **⋮** de la columna **Acciones** (opción **Dar de baja**); el modal pide el motivo y la fecha de baja (editable, sin fechas futuras). La fecha y el motivo quedan guardados y la novedad aparece automáticamente en la quincena de la fecha de baja como Renuncia o Baja, con estado Registrado y sin descuento. No es necesario registrarla otra vez en Permisos.

Si un valor no coincide, primero pulse Actualizar y luego Ctrl+F5. Las novedades se recalculan con las reglas vigentes.

### 5.4 Editar o eliminar registros

Los botones Editar y Eliminar están disponibles en Asistencia y llegada, en el detalle de Novedades y en la tabla Novedades registradas de Permisos. Al editar se abre un formulario con la fecha, el tipo, la entrada programada, la entrada, la salida, la comida, la observación y el soporte (en Asistencia la comida se escribe en minutos).

**Empleado que sí trabajó pero no marcó:** si el sistema generó una **Falta injustificada** automática, en Asistencia y llegada busque la fila del empleado, pulse **Editar**, cambie el **Tipo** a **Retardo** (llegó tarde) o **Salida anticipada**, escriba la **Entrada** y la **Salida** reales y, si aplica, las **Horas a descontar** (por ejemplo 2). Pulse **Guardar cambios**: la falta automática se reemplaza y la nómina se recalcula. Solo el rol **Administrador** puede corregir las horas; el rol **Usuarios** puede editar el tipo y la observación.

- Para subir el soporte que faltaba, pulse Editar, seleccione el archivo y guarde. Si el registro era Permiso no remunerado, cámbielo a Remunerado para que la nómina vuelva a pagar el mínimo ($58.363,50/día) en lugar de descontar $85.000.
- Puede corregir las horas a descontar de un Retardo o Salida anticipada sin cambiar la hora de entrada.
- Si cambia la fecha, el sistema mueve también el registro de llegada de ese día.
- Eliminar pide confirmación y borra la asistencia y su llegada; no se puede deshacer.
- En Permisos, la tabla Novedades registradas permite filtrar por rango de fechas y empleado antes de editar.
- En un **conductor**, el modal se titula «Inicio de jornada del conductor»: permite marcar **Inició jornada** y guarda la hora de inicio. Una novedad de día completo reemplaza el inicio; la falta automática sí se puede reemplazar marcando el inicio.

### 5.5 Accesos de empleados

En **Empleados**, la columna **Acceso** muestra el estado de cada empleado (Sin acceso, Pendiente, Activo, Bloqueado o Inactivo). La opción **Acceso** del menú **⋮** (columna **Acciones**) abre el modal de gestión:

- **Crear acceso:** usuario = cédula del empleado y PIN genérico `0000`; en el primer ingreso el empleado debe crear su PIN personal.
- **Restablecer PIN a 0000:** vuelve el PIN al genérico y cierra las sesiones abiertas.
- **Desbloquear:** quita el bloqueo después de 5 intentos fallidos.
- **Cerrar sesiones:** cierra las sesiones abiertas del empleado.
- **Desactivar / activar acceso:** habilita o inhabilita el ingreso al portal sin cambiar el estado del empleado.

Si el empleado se da de baja, su acceso se desactiva automáticamente; al reactivarlo se vuelve a activar.

### 5.6 Portal móvil del empleado y estación QR

- **Portal del empleado:** `https://nomina-granjero.duckdns.org/empleado`. Ingresa con su cédula como usuario y su PIN. En el primer ingreso con PIN `0000` debe crear un PIN personal de 4 dígitos (no `0000`, no repetido, distinto a la cédula y al año de ingreso).
- **Marcas disponibles:** Entrada, Salida a almuerzo, Regreso de almuerzo y Salida final (puede omitir el almuerzo). En los **conductores**, Entrada se muestra como **Inicio de jornada** y cuenta para el cumplimiento mensual; el almuerzo y la salida final quedan como registro informativo (no afectan horas ni descuentos).
- **Estación QR:** `https://nomina-granjero.duckdns.org/estacion`. Debe abrirse en un PC o tableta de la entrada y tener una sesión de administración iniciada en ese navegador. Muestra un QR que cambia cada 15 segundos y un código manual de 6 dígitos por si la cámara del celular no puede escanear.
- **Escaneo con cámara:** requiere HTTPS y un navegador con lector de códigos (Chrome o Edge en Android). Si no está disponible, use el código manual o el respaldo de la estación.
- **Respaldo en la estación:** si el celular no puede escanear, el empleado escribe su cédula y PIN en la estación; la marca queda como «Sin ubicación».
- **Ubicación (GPS):** al marcar desde el celular, el sistema valida la distancia contra la sede activa más cercana. Si está fuera del radio se guarda con alerta «Fuera del perímetro (N m)»; si no hay GPS, «Sin ubicación».

### 5.7 Domingos y festivos (festivos de Colombia)

La pestaña **Domingos y festivos** gestiona el calendario de festivos no laborados de Colombia:

- **Cargar festivos de Colombia (2026–2040):** carga los festivos de 2026 a 2040 según la Ley 51 de 1983, la Ley Emiliani y la **Ley 2578 de 2026** (que agregó el 9 de julio, Nuestra Señora del Rosario de Chiquinquirá, trasladable al lunes siguiente: 13/07/2026, 12/07/2027, 10/07/2028…). Son **19 fechas por año** y **283 fechas únicas** en total (2030 y 2038 tienen 18 porque Sagrado Corazón y San Pedro y San Pablo coinciden el mismo lunes y se unen en una sola fecha). Ejemplos: Reyes Magos de 2027 es el **lunes 11 de enero** y Chiquinquirá de 2027 el **lunes 12 de julio**. El cálculo es automático por año (fijos, traslado al lunes siguiente y Semana Santa).
- **Agregar festivo:** registra una fecha y un nombre manualmente.
- **Quitar:** elimina el festivo de la lista.
- En los festivos no se generan faltas automáticas ni se programan permisos o vacaciones; el calendario de permisos los marca como omitidos y el resumen de nómina los cuenta como descanso.
- Cualquier acción sobre un festivo no laborado pide confirmación. Si un festivo cae dentro de unas vacaciones programadas, la app avisa y, tras confirmar, quita las filas de vacaciones o faltas automáticas de ese día para que se comporte como domingo.

### 5.8 Resumen mensual de cumplimiento

En **Asistencia y llegada**, la tarjeta **Resumen mensual de cumplimiento** evalúa las llegadas del mes por empleado con la tolerancia de la parte superior (15 minutos por omisión):

- ✅ **Cumple:** llegó dentro de la tolerancia.
- ⚠️ **Medio:** llegó tarde hasta el doble de la tolerancia.
- ❌ **No cumple:** superó el doble de la tolerancia.
- **📝 Novedad:** día con novedad que no tiene hora de llegada (por ejemplo, una novedad de día completo); no cuenta como cumple. Una novedad de día completo prevalece aunque haya marcas previas.
- **Sin registro:** día laboral anterior sin registro.
- **Descanso/festivo:** domingos y festivos.

La tabla muestra empleado, cargo, cumple, medio, no cumple, días evaluados, **% Cumplimiento** (cumple ÷ días evaluados × 100), novedades, sin registro y el botón **Ver días**, que abre el detalle diario del empleado (fecha, día, estado, hora esperada, hora real, minutos tarde, novedad y horas). El bono por cumplimiento (sección 6.9) sigue usando el ranking de puntualidad y la postulación del top 5.

### 5.9 Marcación QR y alertas

La pestaña **Marcación QR y alertas** permite configurar las sedes y revisar las marcas:

- **Sedes:** nombre, latitud, longitud, radio en metros y estado activo/inactivo. El botón **Usar mi ubicación** toma las coordenadas del navegador. Debe quedar al menos una sede activa. El botón **Nueva sede** agrega otra sede; **Editar**, **Activar** y **Desactivar** se usan en la tabla de sedes.
- **Sede más cercana:** si hay varias sedes activas, cada marcación se valida contra la más cercana al punto reportado.
- **Marcas del día:** lista de marcas con empleado, hora, tipo y alerta; se actualiza al elegir la fecha.
- **Alertas recientes:** marcas con ubicación dudosa o sin GPS para revisarlas oportunamente.

## 6. Reglas de nómina

### 6.1 Personal de planta

El personal de planta se paga por 30 días al mes, incluidos los domingos. La quincena se factura con 15 días.

| Concepto | Mensual | Diario |
|---|---|---|
| Sueldo mínimo legal | $1.750.905,00 | $58.363,50 |
| Auxilio de transporte | $249.095,00 | $8.303,17 |
| Bono no prestacional | $550.000,00 | $18.333,33 |
| Total bruto del día | — | $85.000,00 |
| Salud 4% (sobre mínimo) | $70.036,20 | $2.334,54 |
| Pensión 4% (sobre mínimo) | $70.036,20 | $2.334,54 |
| Aportes totales | $140.072,40 | $4.669,08 |
| Neto del día normal | — | $80.330,92 |

Fórmula del neto: sueldo facturado − descuentos + auxilio + bono + pagos adicionales − salud − pensión. El bono y el auxilio no suman para el IBC; salud y pensión se calculan solo sobre el mínimo.

Jornada: en planta puede ser de 8 o 12 horas. El sueldo diario no cambia; el valor/hora se obtiene dividiendo el sueldo diario entre la jornada (8 h = $7.295,44/h; 12 h = $4.863,63/h). Use la jornada real del empleado para que los retardos y salidas anticipadas se descuenten correctamente.

### 6.2 Personal en periodo de prueba

| Cargo | Pago diario | Auxilio | Bono | Aportes |
|---|---|---|---|---|
| Auxiliar de bodega en periodo de prueba | $70.000,00 | No | No | No |
| Conductor en periodo de prueba | $80.000,00 | No | No | No |

Se paga de lunes a sábado. El pago se genera por bloques de 7 días desde el lunes y queda marcado como pagado para evitar duplicados. Al trabajar un domingo o festivo se paga un día adicional del cargo.

### 6.3 Remunerado (incluye Falta justificada)

Remunerado y Falta justificada quedaron unificados en un solo tipo llamado Remunerado. Se paga únicamente el mínimo legal, sin auxilio de transporte y sin bono.

| Concepto | Valor |
|---|---|
| Pago del día | $58.363,50 |
| Auxilio de transporte | $0,00 |
| Bono no prestacional | $0,00 |
| Descuento frente al día normal | $26.636,50 |
| Salud + pensión del día | $4.669,08 |
| Neto del día | $53.694,42 |

El descuento de $26.636,50 corresponde a auxilio $8.303,17 + bono $18.333,33. No es un descuento de $14.000. Requiere soporte; si al cerrar la quincena no tiene anexo, se reclasifica a Permiso no remunerado.

### 6.4 Permiso no remunerado y sanciones

El día no pagado se descuenta por el valor completo del día: $85.000 (sueldo + auxilio + bono). Además, el neto baja exactamente $85.000 frente a un día normal porque salud y pensión se descuentan sobre los días facturados de la quincena.

| Novedad | Descuento bruto | Día adicional | Soporte |
|---|---|---|---|
| Permiso no remunerado | $85.000 por día | No | No exige |
| Falta injustificada | $85.000 por día | 1 día por bloque | Sí |
| Suspensión | $85.000 por día | 1 día por bloque | Sí |

Ejemplo: tres días consecutivos de suspensión forman un bloque. Se cobran 3 días registrados + 1 día adicional = 4 × $85.000 = $340.000.

### 6.5 Vacaciones e incapacidad

- Vacaciones: se pagan al mínimo $58.363,50/día, sin auxilio ni bono. Derecho anual de 15 días hábiles (art. 186 CST). La app aplica el mínimo por decisión interna; el art. 192 CST exige salario ordinario, tema a validar con la administración.
- Incapacidad: se paga 2/3 del salario con piso de $58.363,50/día, sin auxilio ni bono (art. 227 CST y CC C-543/2007).
- Ambas requieren soporte.

### 6.6 Domingos y festivos

El personal de planta ya tiene incluido el domingo en los 30 días. Solo se genera un pago adicional si el domingo o festivo se marca expresamente como trabajado.

| Grupo | Pago adicional |
|---|---|
| Planta | $52.527,00 |
| Periodo de prueba | Un día del cargo: $70.000 o $80.000 |

Registro: en Asistencia diaria use Descanso / Festivo con entrada y salida. En periodo de prueba también puede usar el botón Registrar domingo/festivo trabajado.

Los festivos se administran en la pestaña **Domingos y festivos** (ver sección 5.7). Se pueden cargar los de Colombia de 2026 a 2040, agregar uno manual o quitar fechas. En un festivo no laborado no se generan faltas automáticas y cualquier acción pide confirmación.

### 6.7 Retardo y salida anticipada

Se descuentan por horas. La tarifa horaria de planta es $4.863,63 (mínimo ÷ 12) o $7.295,44 (mínimo ÷ 8), según la jornada del empleado. Ejemplo: 2 horas de retardo en jornada de 12 h = $9.727,25; en jornada de 8 h = $14.590,88.

Para registrarlos use Permisos (rango de fechas), seleccione Retardo o Salida anticipada y complete Horas de retardo y Horas a descontar. El sistema guarda las horas y las resta del neto en el resumen y en Novedades. Si el retardo se tolera o se autoriza sin descuento, deje Horas a descontar en 0.

Ejemplo: 2,5 horas de retardo con descuento completo = $12.159,06 (el sistema usa la tarifa exacta $4.863,625/h). Si solo se descuenta 1 hora, el neto baja $4.863,63.

### 6.8 Tabla resumen de novedades

| Novedad | Pago del día | Auxilio | Bono | Descuento bruto | Baja neta vs normal |
|---|---|---|---|---|---|
| Asistencia normal | $58.363,50 | Sí | Sí | $0 | $0 |
| Remunerado / Falta justificada | $58.363,50 | No | No | $26.636,50 | $26.636,50 |
| Permiso no remunerado | $0 | No | No | $85.000,00 | $85.000,00 |
| Falta injustificada / Suspensión | $0 | No | No | $85.000 + extra | $85.000 por día |
| Vacaciones | $58.363,50 | No | No | $26.636,50 | $26.636,50 |
| Incapacidad | $58.363,50 (piso) | No | No | $26.636,50 | $26.636,50 |
| Descanso/Festivo trabajado | Normal + adicional | Según día | Según día | $0 | +$52.527 |
| Retardo / Salida anticipada | Según horas | Según día | Según día | Por horas | Por horas |
| Renuncia / Baja | No genera pago ni descuento | — | — | $0 | $0 |

### 6.9 Bono por cumplimiento (top 5)

El bono por cumplimiento se calcula con los registros de Asistencia y llegada. Solo cuentan los días con hora de llegada registrada y se postula a los cinco primeros del ranking mensual.

| Puesto | Monto |
|---|---|
| 1.° | $170.000,00 |
| 2.° | $130.000,00 |
| 3.° | $90.000,00 |
| 4.° | $70.000,00 |
| 5.° | $40.000,00 |

- Cumple = 1 punto; Medio = 0,5 puntos; No cumple = 0.
- El ranking ordena por días Cumple, luego por porcentaje de cumplimiento y luego por menor promedio de minutos tarde.
- En Bonos y cumplimiento seleccione el mes y pulse Calcular ranking.
- Pulse Postular top 5 para asignar automáticamente los cinco puestos, o Postular 1.° a 5.° en cada fila.
- La postulación es solo un registro: no se suma automáticamente a la nómina ni al total de bonos de Inicio.
- Un puesto solo puede tener un empleado por mes. Para corregir use Ajuste manual de puestos.
- La postulación no genera un pago automático en la nómina.

## 7. Nómina de planta

Vaya a Nómina - Planta, seleccione el mes y la quincena. La pestaña muestra una tarjeta con totales y la tabla de empleados. Revise siempre antes de exportar o cerrar.

- Quincena 1: días 1 al 15.
- Quincena 2: días 16 al último día del mes.
- La tabla detalla día, auxilio, bono, salud, pensión, dominical/festivo, descuento bruto y neto.
- Use Exportar para CSV, Excel, PDF o ZIP.
- Use Cerrar quincena solo después de revisar novedades y soportes.

**Días a pagar** es la suma de días-empleado de la quincena: cada empleado de planta liquida 15 días (28 empleados × 15 = 420). No es dinero ni días calendario; si alguien entra o pasa a planta a mitad de periodo, sus días se prorratean.

El botón **Actualizar resumen** vuelve a calcular la quincena seleccionada con los datos actuales. El **PDF resumen** de la nómina (también el de Periodo de prueba) se genera en hoja horizontal para aprovechar el ancho e incluye las columnas **EPS** y **Fondo de pensiones** por empleado; si un dato está vacío se muestra un guion (`-`) y los nombres largos se ajustan hasta en dos líneas.

### 7.1 Valores de nómina por año (SMLMV, auxilio, bono, festivo y periodo de prueba)

La app guarda los valores de nómina de cada año en una tabla y los usa automáticamente en los meses de ese año. El año **2026** viene cargado con SMMLV $1.750.905/mes, auxilio $249.095/mes, bono no prestacional $550.000/mes, festivo trabajado de planta $52.527, auxiliar en periodo de prueba $70.000/día y conductor en periodo de prueba $80.000/día. El botón **Valores de nómina** de la pestaña **Nómina - Planta** (solo visible para el rol **Administrador**) abre la configuración:

1. En la tabla se ven los años configurados con sus seis valores. Al abrir se propone el año siguiente (por ejemplo 2027).
2. En **Configurar año** elija el año y revise los valores. Si el año aún no existe, se precargan los valores efectivos heredados del último año configurado; si ya existe, se cargan los suyos.
3. Escriba **SMLMV mensual**, **Auxilio transporte/mes**, **Bono no prestacional/mes**, **Festivo trabajado planta**, **Auxiliar prueba ($/día)** y **Conductor prueba ($/día)**, y pulse **Guardar valores**. La app calcula sola: sueldo diario (SMLMV ÷ 30), auxilio diario, bono diario ($/30), salud y pensión (4 % + 4 % sobre el SMLMV), total del día y neto. Las dos tarifas de prueba son el pago diario del cargo en periodo de prueba (sin auxilio ni bono).
4. Pulse **Aplicar a empleados** en la fila del año para actualizar las fichas. Se abre una **vista previa** con cada empleado activo (planta y periodo de prueba) y el cambio de su tarifa o sueldo (valor actual → nuevo). Al confirmar:
   - **Planta:** actualiza sueldo diario, auxilio y bono; quien tenga **bono 0** lo conserva.
   - **Periodo de prueba:** actualiza la tarifa diaria del cargo (auxiliar o conductor); sigue sin auxilio ni bono.
   - Los empleados inactivos no se tocan.
5. La nómina, los descuentos, las novedades y los pagos de prueba usan el año del mes que se está liquidando: enero de 2027 toma los valores de 2027; diciembre de 2026 sigue usando los de 2026 aunque 2027 ya esté configurado. Si un año no está configurado, se heredan los valores del último año anterior configurado.
6. Los empleados nuevos toman por defecto el sueldo, auxilio, bono o tarifa de prueba del año de su fecha de ingreso. El pase a planta toma los valores de planta del año de la fecha efectiva del pase.
7. Si cambia los valores de un año que ya se usó, los resúmenes de ese año se recalculan con los nuevos valores; revise antes de cerrar nómina. La calculadora de Empleados y las ayudas de montos muestran los valores del año actual (las tablas de este manual resumen 2026 como referencia).

Solo el **Administrador** puede guardar valores o aplicarlos a empleados; el rol **Usuarios** no ve el botón.

## 8. Nómina de periodo de prueba

Vaya a Nómina - Periodo de prueba para ver el resumen quincenal, los empleados activos en prueba y los pagos semanales. Las tarifas diarias del cargo (auxiliar y conductor) se configuran por año en **Nómina - Planta → Valores de nómina** (sección 7.1); los pagos semanales y el pase a planta usan la tarifa del año correspondiente.

### 8.1 Generar pago de 7 días

- Seleccione la fecha del lunes de inicio del bloque.
- Pulse Generar pago 7 días.
- El sistema calcula los días trabajados y los domingos/festivos del bloque.
- El pago queda marcado y no se vuelve a generar para el mismo empleado y semana.
- Consulte los pagos realizados en la tabla de pagos.

### 8.2 Registrar domingo o festivo trabajado

Use el botón Registrar domingo/festivo trabajado, seleccione empleado, fecha, entrada y salida. Se agrega un día del cargo al bloque correspondiente.

## 9. Pase a planta

El pase a planta es manual y solo se realiza desde Nómina - Periodo de prueba.

- Ubique al empleado en la tabla de personal en prueba.
- Pulse Pasar a nómina.
- Se abre un cuadro de confirmación con el cargo actual, el nuevo cargo y el sueldo actual y nuevo.
- Ajuste la Fecha efectiva del pase. No tiene que ser el día en que registra la novedad: puede ser una fecha anterior o posterior.
- Si la fecha no es inicio de quincena, el sistema avisa y prorratea los días: los anteriores al pase se pagan como prueba y los posteriores como planta.
- Agregue una observación si lo necesita y pulse Confirmar pase.
- El evento queda registrado en Historial y el empleado deja de aparecer en el grupo de prueba.
- El nuevo sueldo, auxilio y bono se toman de **Valores de nómina** del año de la fecha efectiva del pase (sección 7.1).

## 10. Cierre de quincena

El cierre revisa las novedades de la quincena. Si un Remunerado no tiene soporte, se reclasifica a Permiso no remunerado. Por eso debe adjuntar los anexos antes de cerrar.

Lista de chequeo antes de cerrar:

- Todas las novedades del periodo están registradas.
- Los Remunerado, Vacaciones, Incapacidad, Falta injustificada y Suspensión tienen soporte.
- Se revisaron los descuentos en Novedades.
- Se revisaron los totales de la nómina.
- Se exportó una copia para archivo.

## 11. Exportaciones y comprobantes

Cada nómina permite exportar CSV, Excel, PDF y ZIP. Los nombres incluyen el grupo, el mes y la quincena, por ejemplo `nomina_planta_2026-11_q1.xlsx` o `nomina_prueba_2026-11_q2.pdf`.

- CSV: datos para revisión o integración.
- Excel: reporte con hojas de Resumen, Novedades y Bonos.
- PDF: reporte formal para archivo o impresión. El resumen de nómina se genera en hoja horizontal e incluye **EPS** y **Fondo de pensiones** por empleado.
- ZIP: reportes + comprobantes del periodo.
- El ZIP incluye `comprobantes/INDICE_comprobantes.csv` con empleado, código, fechas, novedad, observación, ruta original y estado.

Verifique siempre el grupo exportado: Planta o Periodo de prueba. Los comprobantes se filtran por el grupo de la nómina.

## 12. Normas de uso y seguridad

- Acceso solo para personal autorizado por la administración.
- No comparta usuarios, archivos ni copias de la base con personas externas.
- No modifique `control_horario.db` ni los archivos de la carpeta `static` sin autorización.
- Registre la información real; no use datos de prueba en la base oficial.
- Adjunte soportes legibles y completos antes del cierre.
- Haga copia de seguridad de la base y de la carpeta de comprobantes antes de actualizar.
- Revise los reportes antes de pagar; el sistema calcula, pero la administración valida.
- Las reglas laborales, contables y fiscales deben ser confirmadas por el asesor correspondiente.
- Conserve los soportes y reportes según la política de retención de la empresa.
- La contraseña por defecto **12345678** es solo para el primer ingreso; cámbiela por una personal en **Cambiar contraseña**.
- No comparta su usuario ni su contraseña. Cada persona debe entrar con su propia cuenta.
- Solo el **Administrador** puede restablecer contraseñas de otras cuentas; si olvida la suya, pida el restablecimiento a la Administración.

## 13. Solución de problemas

| Problema | Causa probable | Solución |
|---|---|---|
| No se ven los últimos cambios | Caché del navegador o pestaña sin actualizar. | Pulse Actualizar en la pestaña y luego Ctrl+F5. |
| Un empleado no aparece en la nómina correcta | Cargo mal seleccionado. | Revise el cargo en Empleados; el grupo se deriva del cargo. |
| Falta anexo | No se adjuntó soporte. | Adjunte el archivo en Asistencia o Permisos y vuelva a revisar Novedades. |
| No deja cerrar la quincena | Hay Remunerado sin soporte o datos pendientes. | Complete los anexos y revise Novedades antes de cerrar. |
| No genera el pago semanal | El bloque ya fue pagado o la fecha no es lunes. | Consulte pagos y seleccione el lunes correcto. |
| El PDF/Excel no descarga | Bloqueo de ventana emergente o error del navegador. | Permita descargas/ventanas y reintente. |
| La app no abre | El servidor no está corriendo o el puerto está ocupado. | Ejecute de nuevo `run.bat` y revise la ventana del servidor. |
| Olvidé la contraseña de administración | La cuenta no tiene recuperación por correo. | Pida al Administrador que use **Restablecer clave** en **Cuentas de administración**; la clave por defecto es `12345678`. |
| La cuenta quedó bloqueada | 5 intentos fallidos. | El Administrador debe desbloquearla o restablecer la clave. |
| El empleado no puede marcar | No ha cambiado el PIN `0000`, está bloqueado o no tiene acceso. | Revise **Empleados → ⋮ → Acceso**; restablezca el PIN a `0000` o desbloquee la cuenta. |
| Una fila dice «Guardando…» o «Error, reintentando» | La conexión falló o el servidor no responde. | Espere unos segundos: la fila reintenta sola. Si sigue en error, revise la conexión y pulse Actualizar. |
| Una fecha aparece como festivo y no deja guardar sin preguntar | La fecha está en la lista de festivos no laborados. | Confirme el aviso si realmente se trabajó o quite el festivo en **Domingos y festivos**. |
| No aparece el detalle al hacer clic en una tarjeta de Novedades | Los datos de la pestaña están desactualizados. | Pulse **Actualizar** en Novedades y vuelva a hacer clic en la tarjeta. |
| El % de cumplimiento no coincide con lo esperado | Hay novedades sin hora de llegada o días sin registro que no suman a los días evaluados. | Revise **Ver días** en la tabla de cumplimiento para ver el estado de cada día. |
| El botón «Ver resumen» no muestra datos | El mes seleccionado no tiene registros o la pestaña está desactualizada. | Elija el mes, pulse **Ver resumen**; si sigue vacío, pulse **Cargar día** o Ctrl+F5. |
| Una falta injustificada automática aparece para alguien que sí trabajó | El empleado no marcó con el QR o el portal. | En Asistencia y llegada, **Editar** la fila, cambiar **Tipo** a **Retardo** o **Salida anticipada**, escribir entrada, salida y horas a descontar, y **Guardar cambios**. |
| No se ven los cambios nuevos aunque ya se actualizó el programa | Caché antigua del navegador. | Pulse **Ctrl+F5** una vez; la app ya envía los archivos sin caché. |

## 14. Glosario

| Término | Significado |
|---|---|
| Planta | Grupo de nómina con mínimo + auxilio + bono y aportes. |
| Periodo de prueba | Grupo con pago diario sin auxilio, bono ni aportes. |
| Quincena | Periodo de pago: días 1–15 o 16–fin de mes. |
| Novedad | Ausencia, retardo, sanción, vacación, incapacidad o festivo. |
| Anexo/Soporte | Documento que respalda una novedad. |
| IBC | Base sobre la que se calculan salud y pensión; en la app, el mínimo. |
| SMMLV | Salario mínimo mensual legal vigente. |
| Auxilio de transporte | Pago no prestacional para desplazamiento. |
| Bono no prestacional | Pago interno que no suma para IBC. |
| Neto | Valor a pagar después de descuentos y aportes. |
| Sanción | Falta injustificada o Suspensión con día adicional por bloque. |
| Bloque | Días consecutivos de sanción; genera un día adicional. |

## 15. Anexo A: valores vigentes 2026 (referencia)

> Los valores de cada año se configuran en **Nómina - Planta → Valores de nómina** (sección 7.1). Esta tabla resume los valores de 2026; la app usa los del año del periodo que se liquida.

| Concepto | Valor |
|---|---|
| SMMLV 2026 mensual | $1.750.905,00 |
| Día mínimo legal | $58.363,50 |
| Auxilio de transporte mensual | $249.095,00 |
| Auxilio de transporte diario | $8.303,17 |
| Bono no prestacional mensual | $550.000,00 |
| Bono no prestacional diario | $18.333,33 |
| Día bruto planta | $85.000,00 |
| Quincena bruta planta | $1.275.000,00 |
| Mes bruto planta | $2.550.000,00 |
| Salud 4% mensual | $70.036,20 |
| Pensión 4% mensual | $70.036,20 |
| Aportes mensuales | $140.072,40 |
| Neto mensual planta | $2.409.927,60 |
| Neto quincenal planta | $1.204.963,80 |
| Neto diario normal planta | $80.330,92 |
| Remunerado: pago del día | $58.363,50 |
| Remunerado: descuento | $26.636,50 |
| Remunerado: neto del día | $53.694,42 |
| Permiso no remunerado / sanción: descuento bruto | $85.000,00 |
| Domingo/festivo trabajado planta | $52.527,00 |
| Prueba Auxiliar | $70.000,00/día |
| Prueba Conductor | $80.000,00/día |

## 16. Anexo B: flujo rápido

### 16.1 Diario

- Abrir la app y verificar la fecha.
- Registrar asistencia y novedades del día.
- Adjuntar soportes.
- Revisar que no queden novedades sin tipo.

### 16.2 Semanal (periodo de prueba)

- Seleccionar el lunes del bloque.
- Generar pago 7 días.
- Revisar empleados, días y valores.
- Confirmar que el bloque quedó pagado.

### 16.3 Quincenal

- Revisar Novedades de la quincena.
- Completar anexos faltantes.
- Revisar nómina de planta o prueba.
- Exportar copia CSV/Excel/PDF/ZIP.
- Cerrar la quincena.
- Archivar reportes y soportes.

## 17. Anexo C: primer ingreso y cuentas

1. Abra `https://nomina-granjero.duckdns.org/` en el navegador.
2. Escriba el usuario asignado por el Administrador y la contraseña inicial **12345678** (o la que le hayan restablecido).
3. Al entrar, pulse **Cambiar contraseña** y elija una contraseña personal de mínimo 8 caracteres.
4. Según su rol visible (**Administrador** o **Usuarios**) verá las pestañas y botones permitidos.
5. Los **empleados** no usan esta pantalla: entran por `/empleado` con su cédula y PIN inicial `0000`, y crean su PIN personal.
6. Si olvida la contraseña, pida al Administrador que la restablezca desde **Cuentas de administración → Restablecer clave**.

## Control de cambios del manual

| Versión | Fecha | Cambio |
|---|---|---|
| 1.0 | 2026-12-01 | Manual inicial para usuario nuevo, con índice, reglas y flujos. |
| 1.1 | 2026-12-01 | Permisos: horas de retardo y horas a descontar; ejemplos y campos nuevos. |
| 1.2 | 2026-12-01 | Botón Registrar novedad y modal de confirmación con el detalle de la novedad. |
| 1.3 | 2026-12-01 | Renuncias y bajas visibles en Novedades en la quincena de la fecha de retiro. |
| 1.4 | 2026-12-03 | Edición/eliminación de registros, jornada de 8 h, pestaña unificada Asistencia y llegada y pase a planta con fecha editable y prorrateo. |
| 1.5 | 2026-12-03 | Bonos y cumplimiento unificados, ranking de puntualidad y postulación automática del top 5; el bono es solo un registro y no se suma a la nómina. |
| 1.6 | 2026-12-19 | Roles visibles Administrador y Usuarios; restablecimiento de contraseña por el Administrador (clave por defecto 12345678); modal de baja con motivo y fecha editable; accesos de empleados, portal móvil, estación QR, marcación y alertas. |
| 1.7 | 2026-12-19 | Datos de EPS y fondo de pensiones por empleado en la ficha, la tabla y el PDF resumen horizontal; columna Acciones con botón ⋮ (Editar, Acceso, Dar de baja o Reactivar) fija a la derecha. |
| 1.8 | 2026-12-26 | Festivos de Colombia 2026–2027 con aviso y confirmación, conflicto con vacaciones y faltas automáticas; asistencia diaria con pendientes arriba/registrados abajo, resumen del personal y autoguardado; resumen mensual de cumplimiento con detalle diario; conductores con hora de inicio visible y menú completo informativo de marcas; columna Editado por y tarjetas de Novedades clicables. |
| 1.9 | 2026-12-26 | Festivos de Colombia ampliados de 2026 a 2040 (18 fechas por año, 268 fechas únicas; se unen las celebraciones que coinciden el mismo lunes). |
| 1.10 | 2026-12-26 | Ley 2578 de 2026: Nuestra Señora del Rosario de Chiquinquirá (9 de julio trasladable; 19 fechas por año y 283 únicas). Tarjetas del resumen del día clicables con detalle por empleado; edición completa desde Asistencia (convertir falta automática en Retardo con horas); Novedades con Horas desc. y Ver detalle por empleado; botones de Inicio y Nómina con etiquetas claras; archivos sin caché. |
| 1.11 | 2026-12-26 | Valores de nómina por año (SMLMV, auxilio, bono y festivo de planta): configuración en Nómina - Planta, cálculo automático de derivados, vista previa y aplicación a empleados activos de planta; la nómina usa los valores del año del periodo. |
| 1.12 | 2026-12-26 | Tarifas diarias de periodo de prueba (auxiliar y conductor) configurables por año en Valores de nómina; la vista previa y Aplicar a empleados incluyen a los activos de prueba; cálculos, pagos semanales y alta de empleados usan la tarifa del año. |
| 1.13 | 2026-12-26 | Faltas automáticas: al marcar entrada se reemplazan por normal o Retardo; se pueden quitar en bloque las del día si la estación falló y no se regeneran al eliminar o corregir una falta automática. «Editado por» distingue Sistema (automática) y Sin edición manual. Explicación de Días a pagar. |

Soporte: consulte con el administrador del sistema o el área contable de Huevos El Granjero.

---

**Soporte:** consulte con el administrador del sistema o el área contable de Huevos El Granjero.