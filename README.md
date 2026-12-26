# Programa de Control de Personal y Horario

Aplicación web local (Python estándar + SQLite) para Huevos El Granjero.

## Requisitos
- Python 3.10 o superior (probado con 3.14).
- **Obligatorio:** `openpyxl`. El programa lo importa al iniciar y lo usa para exportar XLSX;
  sin él la app no arranca. Instalación: `python -m pip install openpyxl`.
  En este PC, donde `python` no está en el PATH: `py -3.14 -m pip install openpyxl`.
- **Opcional:** `pillow` (solo para incrustar el logo en el Excel). Si no está instalado,
  la exportación a Excel funciona igual, pero sin la imagen del logo.
  Instalación opcional: `python -m pip install pillow`
- **Obligatorio para la estación QR:** `qrcode` (genera el QR en SVG sin internet).
  Instalación: `python -m pip install qrcode` (o `pip install -r requirements.txt`).

## Ejecución
1. Abrir la carpeta `programa`.
2. Doble clic en `run.bat` (Windows) o ejecutar `python app.py`.
3. Se abrirá el navegador en http://127.0.0.1:8000.

Variables de entorno opcionales:
- `PORT=8080` para cambiar el puerto.
- `HOST=0.0.0.0` para permitir acceso desde la red local (intranet).
- `NO_BROWSER=1` para no abrir el navegador automáticamente.
- `ASISTENCIA_DB=<ruta>` para usar otra base de datos (útil en pruebas).
- `ASISTENCIA_COOKIE_SECURE=1` para que la cookie de sesión viaje solo por HTTPS.

## Acceso y seguridad
- El programa pide **usuario y contraseña** para entrar. La pantalla inicial es el login.
- Roles internos y nombres visibles: `superadmin` → **Administrador** (todas las funciones:
  crea, bloquea y desbloquea cuentas de administración y restablece la contraseña de
  cualquier cuenta, incluidas las de otros Administradores), `administrador` → **Usuarios**
  (gestiona empleados, asistencia, nómina y accesos de empleados) y `empleado` →
  **Empleado** (entra por el portal móvil `/empleado`; el login web de administración rechaza
  ese rol).
- Contraseña por defecto de cuentas de administración: **12345678** (mínimo 8 caracteres).
  El Administrador puede crear cuentas con la clave por defecto y usar **Restablecer clave**
  en cualquier cuenta (incluida la propia): cierra todas las sesiones de esa cuenta,
  desbloquea y limpia `must_change`. La clave nunca se guarda en el historial.
- Baja de empleados: la opción **Dar de baja** del menú **⋮** en la columna **Acciones** de
  Empleados abre un modal con motivo (Retiro voluntario, Terminación de contrato, Despido u
  Otro con texto) y fecha de baja editable (por defecto hoy, sin fechas futuras; el servidor
  también valida formato y no futura). **Reactivar** aparece en el mismo menú cuando el
  empleado está inactivo.
- Las contraseñas y los PIN se guardan como huella **scrypt**; nunca en texto plano.
- La sesión es una cookie `HttpOnly`, `SameSite=Lax`, con renovación de 30 días.
- Cambio de contraseña de administradores: botón **Cambiar contraseña** en la cabecera
  (exige la actual, mínimo 8 caracteres, distinta de la anterior; cierra las demás sesiones).
- El **Historial** guarda el usuario que hizo cada cambio (`history.user_id`); las filas
  antiguas aparecen sin usuario.
- Los accesos de empleados se crean **uno por uno** desde **Empleados → Acceso**: usuario =
  cédula, PIN genérico `0000` y cambio obligatorio en el primer ingreso. Con PIN `0000` no se
  puede marcar. Tras 5 intentos fallidos la cuenta se bloquea; el administrador solo puede
  desbloquear, restablecer el PIN a `0000` (cierra sesiones) o desactivar/reactivar el acceso.
  El PIN personal no se muestra nunca.
- La cuenta superadmin `BolivarH` se crea en la base real con un script de un solo uso cuya
  contraseña llega por variable de entorno y no se escribe en archivos.
- En producción, publicar detrás de HTTPS (Caddy) y activar `ASISTENCIA_COOKIE_SECURE=1`.

## Portal móvil del empleado y estación QR
- **Portal del empleado:** `http://<servidor>/empleado`. Primer ingreso con cédula + PIN
  `0000`; el sistema obliga a crear un PIN personal (4 dígitos, no `0000`, no repetido, no la
  cédula ni el año de ingreso). Luego el empleado registra **Entrada**, **Salida a almuerzo**,
  **Regreso de almuerzo** y **Salida final** (puede omitir el almuerzo). En los conductores
  Entrada se muestra como **Inicio de jornada** (su hora cuenta para el cumplimiento) y el
  almuerzo y la salida final quedan como registro informativo. Para marcar debe escanear el QR
  de la estación o escribir el código manual de 6 dígitos.
- **Estación fija:** `http://<servidor>/estacion` (requiere sesión de administración abierta
  en ese navegador). Muestra un QR que cambia cada 15 s y su código manual. El servidor acepta
  la ventana actual y la anterior (máximo 30 s).
- **Respaldo en la estación:** si el celular no puede escanear, el empleado escribe cédula + PIN
  en la estación; esa marca queda como «Sin ubicación».
- **Ubicación:** la sede y el radio (150 m por omisión) se configuran en **Asistencia →
  Alertas de marcación y estación QR**. Si el GPS está fuera del radio, la marca se guarda con
  alerta «Fuera del perímetro (N m)»; si no hay GPS, «Sin ubicación»; si la sede no tiene
  coordenadas, «Sede sin coordenadas configuradas».
- **Cámara del celular:** el escaneo con cámara necesita HTTPS y un navegador con
  `BarcodeDetector` (Chrome/Edge de Android). Sin eso se usa el código manual de 6 dígitos.
- Al marcar se actualiza la asistencia del día (entrada, salida, almuerzo, horas y alerta)
  sin sobrescribir el tipo de ausencia ni los descuentos manuales.
- **Faltas automáticas:** si un empleado activo no marca ni tiene novedad, el vigilante
  (revisa cada 5 minutos) genera una `Falta injustificada` `Automática` a las 3 horas de su
  entrada programada, solo en días laborales de su ficha (`L-V` o `L-S`) y **nunca en festivo,
  domingo ni días anteriores al ingreso**. Se apaga con `ASISTENCIA_FALTAS_AUTO=0`. Al
  registrar la marca de entrada del día, la falta automática se reemplaza por `Ninguna` si
  llegó dentro de la tolerancia o por `Retardo` con su descuento si llegó tarde. Si la
  estación QR falló, el botón **Quitar faltas automáticas del día** elimina solo las faltas
  automáticas sin marcas de la fecha seleccionada (sin tocar marcas ni otros registros) y
  tanto esas fechas como las faltas eliminadas o corregidas a mano quedan bloqueadas en
  `auto_absence_skips` para que el vigilante no las regenere.

## Datos
- Base de datos: `programa/control_horario.db` (se crea automáticamente).
- Soportes: `comprobantes de nomina/<fecha>/`.
- Respaldo: copiar `control_horario.db` y la carpeta de comprobantes.

## Manual de usuario
El manual completo para una persona nueva está en `Manuales de usuario/MANUAL_DE_USUARIO.docx`
(también disponible como `.pdf`, `.html` y `.md`), versión 1.13 (26/12/2026). Incluye índice, puesta en marcha, reglas de
nómina, tabla de novedades, flujo quincenal, exportaciones, normas de uso y solución de
problemas.

## Módulos de la interfaz
- **Inicio:** indicadores del mes, botones **Actualizar resumen** (recalcula las cifras del mes), **Ir a Asistencia y llegada**, **Ver nómina planta** y **Ver nómina prueba**, manual rápido y accesos directos.
- **Empleados:** alta, edición, baja lógica (Inactivo), reactivación, filtro por cargo,
  botón "Asignar salarios automáticos", datos **EPS** y **Fondo de pensiones** (texto libre
  opcional, máximo 80 caracteres) en la ficha y en la tabla (EPS 200 px y Fondo 150 px; los
  nombres oficiales muy largos se ajustan en varias líneas y la página aprovecha pantallas
  anchas), columna **Acceso** (Sin acceso /
  Pendiente / Activo / Bloqueado / Inactivo), tarjeta **Accesos y seguridad** con contadores
  y filtros rápidos, y columna **Acciones** fija a la derecha con un botón **⋮** que despliega
  el menú **Editar** (abre la ficha), **Acceso** (modal de gestión: crear acceso, restablecer
  PIN a 0000, desbloquear, cerrar sesiones, desactivar/reactivar) y **Dar de baja** o
  **Reactivar**. El rol
  Administrador (superadmin) ve además la
  tarjeta **Cuentas de administración** para crear, bloquear/desbloquear y restablecer la
  contraseña de cualquier cuenta de administración. La baja usa un modal con motivo y fecha editable. El cargo define el grupo (planta o prueba) y en
  planta se elige **Jornada 8 horas** o **Jornada 12 horas**. Cargos base: Auxiliar de
  Bodega, Conductor y **Asistente Administrativo** (planta); las variantes en periodo
  de prueba se registran con su tarifa diaria.
- **Asistencia y llegada:** grilla única por fecha con **pendientes arriba** (orden alfabético)
  y **ya registrados abajo** (por hora de registro), contador de pendientes y **Resumen del
  personal del día** (tarjetas clicables que abren el detalle de empleados de cada grupo; son
  del día seleccionado). Entrada programada (07:00 por omisión), tolerancia (15 min por omisión),
  comida individual (min), tipos de ausencia, minutos tarde y resultado (✅ Cumple, ⚠️ Medio,
  ❌ No cumple). **Autoguardado** al cambiar o salir de un campo, con indicador **Guardando… /
  Guardado / Error, reintentando**; refresco silencioso cada 30 s y aviso al salir con filas
  sin guardar. Solo se guardan filas con datos. Retardo y salida anticipada se descuentan por
  horas según la jornada. Cada fila tiene **Editar** (modal completo: permite cambiar el tipo de novedad, por ejemplo una Falta injustificada automática a Retardo o Salida anticipada, con horas a descontar, observación y soporte) y **Eliminar**. Los **conductores**
  tienen la casilla **Inició jornada** (hora visible en la fila `Inicio: HH:MM`, cuenta para
  el cumplimiento); su almuerzo y salida final son solo informativos. Si se trabaja un
  domingo/festivo, elige `Descanso / Festivo` con entrada y salida.
  Incluye el **Resumen mensual de cumplimiento** por empleado (cumple/medio/no cumple,
  novedad, sin registro, descanso/festivo, % de cumplimiento) con **Ver días** y modal de
  detalle diario.
- **Novedades (quincena / mes):** resumen por empleado y detalle de cada novedad con estado
  `Con anexo`, `Falta anexo`, `Registrado` o `Sin novedad`. Puedes filtrar solo las que faltan
  anexo, incluir filas sin novedad, abrir el comprobante, editar/eliminar cada registro y
  descargar el Excel. Las **renuncias y bajas** aparecen automáticamente en la quincena de
  la fecha de retiro registrada en Empleados, como `Renuncia` o `Baja`, sin descuento.
  Las **tarjetas KPI** (Novedades registradas, Con anexo, Faltan anexo, Empleados con novedad
  y Descuento total) son clicables y abren un modal con el detalle que suma su total
  (excluyendo filas «Sin novedad»). Las tablas «Detalle de novedades» y «Novedades
  registradas» incluyen la columna **Editado por** (usuario y fecha/hora de la última edición
  manual, con recuperación desde el historial; las filas automáticas dicen «Sistema (automática)»
  y los registros antiguos sin dato «Sin edición manual»). La tabla **Validación por empleado** agrega
  la columna **Horas desc.** y el botón **Ver detalle** por empleado (novedades del periodo
  con horas/días descontados, valor, anexo y observación).
- **Permisos (rango de fechas):** permisos de varios días con soporte opcional, tabla de
  reglas de descuento y campo **Entrada programada** para autorizar llegar tarde. Con el tipo
  **Retardo** o **Salida anticipada** aparecen **Horas de retardo** y **Horas a descontar**;
  puedes descontar menos de lo registrado o dejar 0 para que no haya descuento. El botón
  **Registrar novedad** abre un cuadro de confirmación. La tabla **Novedades registradas**
  permite filtrar por rango/empleado y editar el tipo, las horas, la observación o subir el
  soporte que faltaba (por ejemplo, para que un Remunerado no quede como no remunerado).
  El **calendario** de días permite seleccionar varios días y marca como omitidos domingos,
  días no laborales y **festivos**.
- **Domingos y festivos:** carga los festivos de Colombia de 2026 a 2040 (Ley 51 de 1983,
  Ley Emiliani y Ley 2578 de 2026: Nuestra Señora del Rosario de Chiquinquirá, 9 de julio
  trasladable; 19 fechas por año, 283 fechas únicas porque en 2030 y 2038 Sagrado Corazón y
  San Pedro y San Pablo coinciden el mismo lunes), permite agregar o quitar festivos
  manualmente y registrar domingos/festivos trabajados.
  En festivo no se generan faltas automáticas; cualquier acción sobre un festivo pide
  confirmación. Si un festivo cae en vacaciones o permisos ya programados, avisa y tras
  confirmar quita las filas de ese día (se comporta como domingo).
- **Bonos y cumplimiento:** pestaña única. Calcula el **ranking mensual de puntualidad**
  con los registros de llegada y permite **postular el top 5** a los puestos 1.° a 5.°
  ($170.000, $130.000, $90.000, $70.000 y $40.000). El bono es **solo postulación**: no se
  suma a la nómina ni al total de bonos de Inicio. También permite el ajuste manual de
  puestos y el registro de bonos individuales.
- **Nómina - Planta:** una tarjeta por quincena (1-15 o 16-fin de mes), botón **Actualizar resumen** (recalcula la quincena), con totales, exportaciones CSV/Excel/PDF/ZIP y cierre. Detalla día, auxilio, bono, salud, pensión,
  dominical, descuento bruto y neto. El **PDF resumen** (planta y periodo de prueba) se genera
  en hoja horizontal e incluye **EPS** y **Fondo de pensiones** por empleado (guion si están
  vacíos). El botón **Valores de nómina** (solo Administrador) abre la configuración de
  valores por año (SMLMV, auxilio, bono no prestacional, pago festivo de planta y tarifas
  diarias de auxiliar/conductor en periodo de prueba), con vista previa para aplicarlos a los
  empleados activos de planta y de periodo de prueba.
- **Nómina - Periodo de prueba:** resumen quincenal, botón **Generar pago 7 días** desde
  los lunes, consulta de pagos, botón **Pasar a nómina** (solo aquí) y registro manual de
  domingo/festivo trabajado.
- **Historial:** auditoría de cambios.

## Reglas de nómina
- **Valores por año:** la tabla `payroll_values` guarda SMLMV mensual, auxilio mensual, bono
  no prestacional mensual, pago festivo de planta y tarifas diarias de auxiliar y conductor
  en periodo de prueba por año (2026 sembrado con los valores base). La nómina, descuentos,
  novedades, pagos semanales de prueba y altas de empleados usan los valores del año del
  periodo; si un año no está configurado, hereda el último año anterior. **Aplicar a
  empleados** actualiza en planta `daily_salary`, `transport_allowance` y `bonus_monthly`
  (bono 0 se conserva) y en periodo de prueba solo `daily_salary` (tarifa del cargo, sin
  auxilio ni bono). El bono del año se aplica a quien tenga bono distinto de 0.
- Jornada configurable: **8 o 12 h** por empleado. El valor/hora es sueldo diario ÷ jornada.
- **Planta:** $58.363,50/día de sueldo + $8.303,17/día de auxilio + $18.333,33/día de
  bono no prestacional = **$85.000/día**. Salud 4% y pensión 4% solo sobre el mínimo
  ($2.334,54/día por cada aporte). Bruto mensual $2.550.000 y neto $2.409.927,60.
- **Periodo de prueba:** Auxiliar $70.000/día y Conductor $80.000/día, de lunes a sábado,
  sin auxilio, sin bono y sin aportes. El pago semanal se genera desde los lunes y queda
  marcado como pagado. El pase a planta es manual, con fecha efectiva editable y prorrateo
  de la quincena entre prueba y planta.
- **Remunerado (incluye Falta justificada):** paga solo el mínimo ($58.363,50/día);
  descuento $26.636,50/día (auxilio + bono).
- **Permiso no remunerado y sanciones:** descuentan $85.000 del bruto por día
  (sueldo + auxilio + bono) y el neto baja exactamente $85.000 frente a un día normal,
  porque salud y pensión se descuentan sobre los días facturados de la quincena.
  Falta injustificada y Suspensión suman 1 día adicional por bloque/sanción.
- **Vacaciones:** mínimo $58.363,50/día, sin auxilio ni bono; derecho anual de 15 días
  hábiles (art. 186 CST). Decisión interna: se paga el mínimo aunque el art. 192 CST
  exige salario ordinario.
- **Incapacidad:** 2/3 del salario con piso de $58.363,50/día, sin auxilio ni bono
  (art. 227 CST y CC C-543/2007).
- **Bono por cumplimiento:** el ranking usa los días con llegada registrada; ordena por
  días `Cumple`, luego por porcentaje y luego por menor promedio de minutos tarde. Es
  solo postulación: no se suma a la nómina.
- **Domingo/festivo trabajado:** $52.527 adicionales en planta; un día del cargo en prueba.
  Se suma al bloque de pago correspondiente.
- Retardo y salida anticipada: descuento por horas a la tarifa sueldo diario ÷ jornada
  (12 h = $4.863,63/h; 8 h = $7.295,44/h en planta). Se registran desde Permisos indicando
  las horas de retardo y las horas a descontar.
- Requieren anexo: Remunerado, Vacaciones, Incapacidad, Falta injustificada y Suspensión.
  La pestaña Novedades muestra cuáles no lo tienen.
- Cierre de quincena: **Remunerado** sin soporte → Permiso no remunerado.

## Colores corporativos
Tomados del logo: vino `#3B0210`, verde `#2E8B46`, dorado `#F2C230`,
naranja `#EE7F2D` y crema `#FDF8EE`.