import sqlite3
import hashlib
import datetime
import os
import streamlit as st
import pandas as pd
# version 3.0 - 2026-04-25

# ==========================================
# GESTOR DE BASE DE DATOS
# ==========================================
class DatabaseManager: #nombre de base de datos, codigo en python, pero instrucciones SQL dentro de strings, para crear tablas y guardar datos
    def __init__(self): #self permite que las variables dentro vivan en todo el objeto
        ruta = os.path.dirname(os.path.abspath(__file__)) #sirve para que el programa sepa en que carpetea estamos, y asi crear la base de datos ahi mismo, sin importar donde se ejecute el programa
        self.db_path = os.path.join(ruta, 'crudos_ricos_pro.db') #crea una variable que el objeto recordara siempre
        self.conn = sqlite3.connect(self.db_path) # crea la base de datos, si no existe, y se conecta a ella. Si ya existe, simplemente se conecta
        self.cursor = self.conn.cursor() #crea un cursor, que es el objeto que se usa para ejecutar comandos SQL en la base de datos
        self._inicializar_tablas() #llama al metodo de abajo para crear las tablas necesarias si no existen, y para crear el usuario admin inicial

    def _inicializar_tablas(self): #ESTE METODO SON LOS PLANOS DE LA BASE DE DATOS, SI NO EXISTEN LAS TABLAS, LAS CREA. SI YA EXISTEN, NO HACE NADA. ADEMAS CREA UN USUARIO ADMIN INICIAL CON CLAVE 1234
        #escrito en Python, pero instrucciones ('''...''') en SQL.
        # Tabla de usuarios
        self.cursor.execute('''CREATE TABLE IF NOT EXISTS usuarios 
            (id INTEGER PRIMARY KEY, username TEXT UNIQUE, password_hash TEXT, rol TEXT)''') #CREA LA TABLA SOLO SI NO EXISTE, CON LOS CAMPOS ID (NUMERO ENTERO, CLAVE PRIMARIA), USERNAME (TEXTO, UNICO), PASSWORD_HASH (TEXTO), ROL (TEXTO)
        #ID UNICO, USERNAME UNICO, PASSWORD_HASH PARA GUARDAR LA CLAVE DE FORMA SEGURA, ROL PARA SABER SI ES ADMIN O OPERADOR
        # Tabla de movimientos
        self.cursor.execute('''CREATE TABLE IF NOT EXISTS movimientos 
            (id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT, concepto TEXT, 
             monto REAL, moneda TEXT, tipo TEXT, tasa REAL, registrado_por TEXT)''')
        #CORAZON CONTABLE DEL NEGOCIO, AQUI SE GUARDAN TODOS LOS MOVIMIENTOS, CON SU FECHA, CONCEPTO, MONTO, MONEDA (BS O USD), TIPO (INGRESO, GASTO, COMPRA DE DIVISAS, VENTA DE DIVISAS), TASA (EN CASO DE COMPRA/VENTA DE DIVISAS), Y QUIEN LO REGISTRO
        # Agregar nuevas columnas si no existen
        try:
            self.cursor.execute("ALTER TABLE movimientos ADD COLUMN estado TEXT DEFAULT 'completado'")
        except sqlite3.OperationalError:
            pass
        try:
            self.cursor.execute("ALTER TABLE movimientos ADD COLUMN fecha_pago_estimada TEXT")
        except sqlite3.OperationalError:
            pass
        try:
            self.cursor.execute("ALTER TABLE movimientos ADD COLUMN categoria_gasto TEXT")
        except sqlite3.OperationalError:
            pass
        # Tabla de configuracion (Flags de desarrollador)
        self.cursor.execute('''CREATE TABLE IF NOT EXISTS config 
            (clave TEXT PRIMARY KEY, valor INTEGER)''')
        
        # Configuración inicial de funciones especiales (0 = desactivado, 1 = activado)
        configs = [('permiso_tasa', 0), ('permiso_balance', 0)]
        for c, v in configs:
            self.cursor.execute("INSERT OR IGNORE INTO config VALUES (?,?)", (c, v)) #INSERTA LAS CONFIGURACIONES INICIALES SOLO SI NO EXISTEN, PARA CONTROLAR LOS PERMISOS DE LOS USUARIOS SOBRE LA TASA DE CAMBIO Y EL BALANCE TOTAL

        # Crear Admin inicial (admin / 1234)
        pw_hash = hashlib.sha256("1234".encode()).hexdigest() #transforma la clave "1234" en un hash seguro usando SHA-256, para no guardar la clave en texto plano en la base de datos
        self.cursor.execute("INSERT OR IGNORE INTO usuarios (id, username, password_hash, rol) VALUES (1, ?, ?, ?)", #inserta el primer usuario de fabrica
                            ('admin', pw_hash, 'admin'))
        self.conn.commit() #boton de guardar en sql

# ==========================================
# LÓGICA DE STREAMLIT
# ==========================================
#cerebro operativo del programa, aqui se implementan todas las funciones necesarias para manejar el negocio, como registrar movimientos, calcular balance, manejar usuarios, etc. Recibe una instancia de DatabaseManager para interactuar con la base de datos
class SistemaGestion: #controlador central
    def __init__(self, db): #db es un parametro que le pasa el objeto al crear la base de datos
        self.db = db #enchufa bd
        self.user = None #variable para guardar el usuario logueado actualmente, con su id, username y rol
        self._asegurar_configuracion_basica() #llamada basica que asegura donde se puede guardar el precio del dolar

    def _asegurar_configuracion_basica(self):
        self.db.cursor.execute("INSERT OR IGNORE INTO config VALUES (?,?)", ('tasa_calle', 0)) #0 es valor inicial, evita errores si la tasa ya existe o no esta creada
        self.db.conn.commit() #boton de guardar

#LO SIQUIENTE, DECIDE QUIEN ENTRA AL SISTEMA, VERIFICA USUARIO Y CLAVE, Y GUARDA LA SESION ACTIVA EN LA VARIABLE self.user PARA USARLA EN OTRAS FUNCIONES. DEVUELVE TRUE SI EL LOGIN FUE EXITOSO, O FALSE SI FUE FALLIDO
    def login(self, username: str, password: str) -> bool: #USER Y PASS EN TEXTO
        password_hash = hashlib.sha256(password.encode()).hexdigest() #CODIFICA PASS Y BUSCA EN BD
        self.db.cursor.execute( #busca los datos dado que coincidan
            "SELECT id, username, rol FROM usuarios WHERE username=? AND password_hash=?", #? evita inyeccion sql, y se reemplaza por los valores de username y password_hash
            (username, password_hash),
        )
        row = self.db.cursor.fetchone() #dame la primera fila que encuentres
        if row:
            self.user = row #si tiene datos es true y correcto
            return True
        return False

    def logout(self):
        self.user = None #borra datos del sistema hasta siguiente login
#MOTOR DE CALCULO DE BALANCE, RECIBE LOS DATOS DE CADA MOVIMIENTO, Y SEGUN EL TIPO DE MOVIMIENTO, CALCULA CUANTO SUMA O RESTA EN USD Y BS, USANDO LA TASA DE CAMBIO SI ES NECESARIO. DEVUELVE LOS DELTAS EN USD Y BS PARA ACTUALIZAR EL BALANCE TOTAL
    def _matematica(self, tipo, monto, moneda, tasa, modo, estado='completado'):
        m = modo
        if tipo == "Compra de Divisas":
            return monto * m, -monto * tasa * m
        if tipo == "Venta de Divisas":
            return -monto * m, monto * tasa * m
        if tipo == "Cuenta por Cobrar":
            if estado == 'completado':
                return (monto * m, 0.0) if moneda == "USD" else (0.0, monto * m)
            return 0.0, 0.0
        if tipo == "Ingreso":
            return (monto * m, 0.0) if moneda == "USD" else (0.0, monto * m)
        if tipo == "Gasto":
            return (-monto * m, 0.0) if moneda == "USD" else (0.0, -monto * m)
        return 0.0, 0.0
#RESUMEN DE CAJA RECORRIENDO TODOS LOS MOVIMIENTOS, Y USANDO LA FUNCION DE MATEMATICA PARA CALCULAR CUANTO SUMA O RESTA CADA MOVIMIENTO EN USD Y BS, Y ASI OBTENER EL BALANCE TOTAL ACTUAL EN AMBAS MONEDAS. DEVUELVE EL SALDO EN BS Y USD
    def obtener_balance(self):
        saldo_bs = 0.0
        saldo_usd = 0.0
        self.db.cursor.execute("SELECT tipo, monto, moneda, tasa, estado FROM movimientos")
        for tipo, monto, moneda, tasa, estado in self.db.cursor.fetchall():
            delta_usd, delta_bs = self._matematica(tipo, monto, moneda, tasa, 1, estado)
            saldo_usd += delta_usd
            saldo_bs += delta_bs
        return saldo_bs, saldo_usd

    def obtener_movimientos(self):
        self.db.cursor.execute(
            "SELECT fecha, concepto, monto, moneda, tipo, tasa, registrado_por, estado, fecha_pago_estimada, categoria_gasto FROM movimientos ORDER BY fecha DESC, id DESC"
        )
        cols = ["Fecha", "Concepto", "Monto", "Moneda", "Tipo", "Tasa", "Registrado por", "Estado", "Fecha Pago Estimada", "Categoría Gasto"]
        rows = self.db.cursor.fetchall()
        return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)

    def get_config(self, clave: str) -> int:
        self.db.cursor.execute("SELECT valor FROM config WHERE clave=?", (clave,))
        row = self.db.cursor.fetchone()
        return int(row[0]) if row else 0

    def set_config(self, clave: str, valor: int):
        self.db.cursor.execute("UPDATE config SET valor=? WHERE clave=?", (valor, clave))
        self.db.conn.commit()

    def registrar_movimiento(self, tipo, concepto, monto, moneda, tasa, estado='completado', categoria_gasto=None):
        self.db.cursor.execute(
            "INSERT INTO movimientos (fecha, concepto, monto, moneda, tipo, tasa, registrado_por, estado, categoria_gasto) VALUES (?,?,?,?,?,?,?,?,?)",
            (str(datetime.date.today()), concepto, monto, moneda, tipo, tasa, self.user[1], estado, categoria_gasto),
        )
        self.db.conn.commit()

    def deshacer_ultimo(self):
        self.db.cursor.execute("DELETE FROM movimientos WHERE id = (SELECT MAX(id) FROM movimientos)")
        self.db.conn.commit()

    def crear_usuario(self, username, password, rol="operador") -> bool:
        password_hash = hashlib.sha256(password.encode()).hexdigest()
        try:
            self.db.cursor.execute(
                "INSERT INTO usuarios (username, password_hash, rol) VALUES (?, ?, ?)",
                (username, password_hash, rol),
            )
            self.db.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def actualizar_admin(self, username, password):
        password_hash = hashlib.sha256(password.encode()).hexdigest()
        self.db.cursor.execute(
            "UPDATE usuarios SET username=?, password_hash=? WHERE id=1",
            (username, password_hash),
        )
        self.db.conn.commit()

    def obtener_usuarios(self):
        self.db.cursor.execute("SELECT id, username, rol FROM usuarios ORDER BY id")
        return pd.DataFrame(self.db.cursor.fetchall(), columns=["ID", "Usuario", "Rol"])

    def obtener_tasa_calle(self) -> float:
        self.db.cursor.execute("SELECT valor FROM config WHERE clave='tasa_calle'")
        row = self.db.cursor.fetchone()
        return float(row[0]) if row else 0.0

    def obtener_cuentas_por_cobrar(self):
        self.db.cursor.execute(
            "SELECT id, fecha, concepto, monto, moneda, fecha_pago_estimada FROM movimientos WHERE tipo='Cuenta por Cobrar' AND estado='pendiente'"
        )
        rows = self.db.cursor.fetchall()
        total_adeudado = sum(monto for _, _, _, monto, _, _ in rows)
        cols = ["ID", "Fecha", "Cliente", "Monto", "Moneda", "Fecha Pago Estimada"]
        df = pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
        return df, total_adeudado

    def marcar_como_pagado(self, movimiento_id):
        self.db.cursor.execute("UPDATE movimientos SET estado='completado' WHERE id=?", (movimiento_id,))
        self.db.conn.commit()

    def generar_informe_gastos(self):
        self.db.cursor.execute(
            "SELECT categoria_gasto, SUM(monto) FROM movimientos WHERE tipo='Gasto' AND fecha >= date('now', '-7 days') GROUP BY categoria_gasto"
        )
        rows = self.db.cursor.fetchall()
        total_gastado = sum(monto for _, monto in rows)
        df = pd.DataFrame(rows, columns=["Categoría", "Total Gastado"]) if rows else pd.DataFrame(columns=["Categoría", "Total Gastado"])
        return df, total_gastado


def inicializar_sesion():
    if 'logged_in' not in st.session_state:
        st.session_state.logged_in = False
        st.session_state.user = None
        st.session_state.role = None
        st.session_state.username = None
        st.session_state.login_error = ''
    if 'notification' not in st.session_state:
        st.session_state.notification = None
    if 'tipo_movimiento' not in st.session_state:
        st.session_state.tipo_movimiento = 'Ingreso'


def mostrar_login(app):
    st.sidebar.title("Login")
    with st.sidebar.form("login_form", clear_on_submit=False):
        username = st.text_input("Usuario", value="")
        password = st.text_input("Clave", type="password", value="")
        login_button = st.form_submit_button("Ingresar")

        if login_button:
            if app.login(username.strip(), password.strip()):
                st.session_state.logged_in = True
                st.session_state.user = {'id': app.user[0], 'username': app.user[1], 'role': app.user[2]}
                st.session_state.role = app.user[2]
                st.session_state.username = app.user[1]
                st.session_state.login_error = ''
                st.rerun()
            else:
                st.session_state.login_error = 'Usuario o clave incorrectos.'

    if st.session_state.login_error:
        st.sidebar.error(st.session_state.login_error)


def main():
    st.set_page_config(page_title="Crudos y Ricos 🥟", layout="wide")
    db = DatabaseManager()
    app = SistemaGestion(db)
    inicializar_sesion()

    if st.session_state.notification:
        st.success(st.session_state.notification)
        st.session_state.notification = None

    if st.session_state.logged_in:
        app.user = (st.session_state.user['id'], st.session_state.user['username'], st.session_state.user['role'])
        st.sidebar.write(f"**Usuario:** {st.session_state.username}")
        st.sidebar.write(f"**Rol:** {st.session_state.role}")
        if st.sidebar.button("Cerrar sesión"):
            st.session_state.logged_in = False
            st.session_state.user = None
            st.session_state.role = None
            st.session_state.username = None
            st.rerun()

        is_admin = st.session_state.role == 'admin'
        permiso_balance = bool(app.get_config('permiso_balance'))
        permiso_tasa = bool(app.get_config('permiso_tasa'))
        tasa_calle = app.obtener_tasa_calle()

        tabs = ["Registrar", "Balance", "Historial", "Cálculo divisas", "Cuentas por Cobrar", "Informe de Gastos"]
        if is_admin:
            tabs.append("Panel de Desarrollador")

        selected = st.tabs(tabs, key="main_tabs")

        with selected[0]:
            st.header("Registrar Movimiento")
            if is_admin:
                col_text, col_input, col_boton = st.columns([1, 1, 1])
                with col_text:
                    st.markdown("**Tasa:**")
                with col_input:
                    tasa_calle_nueva = st.number_input("", min_value=0.0, value=tasa_calle, format="%.2f", step=0.01, key="tasa_calle_input")
                with col_boton:
                    if st.button("Actualizar", key="update_tasa"):
                        app.db.cursor.execute("UPDATE config SET valor=? WHERE clave='tasa_calle'", (tasa_calle_nueva,))
                        app.db.conn.commit()
                        st.session_state.notification = "Tasa actualizada."
                        st.rerun()

            def reset_registro_form():
                for key in ["concepto", "categoria_gasto", "monto", "moneda", "tasa"]:
                    if key in st.session_state:
                        del st.session_state[key]

            tipo = st.selectbox(
                "Tipo de movimiento",
                ["Ingreso", "Cuenta por Cobrar", "Gasto", "Compra de Divisas", "Venta de Divisas"],
                key="tipo_movimiento",
                on_change=reset_registro_form,
            )
            with st.form("registro_form"):
                col_tipo, col_concepto = st.columns([1, 2])
                col_tipo.write("**Tipo de movimiento**")
                col_tipo.write(tipo)
                concepto = col_concepto.text_input("Concepto", key="concepto")
                categoria_gasto = None
                if tipo == "Gasto":
                    categoria_gasto = st.selectbox("Categoría de Gasto", ["Materia prima", "Gasolina", "Prestamos"], key="categoria_gasto")
                estado = 'pendiente' if tipo == "Cuenta por Cobrar" else 'completado'
                if tipo in ["Compra de Divisas", "Venta de Divisas"]:
                    if tipo == "Compra de Divisas":
                        st.write("**Compra de Divisas:** Ingresa la cantidad de USD que deseas adquirir.")
                        monto_label = "USD a adquirir"
                    else:
                        st.write("**Venta de Divisas:** Ingresa la cantidad de USD que deseas vender.")
                        monto_label = "USD a vender"
                    monto = st.number_input(monto_label, min_value=0.0, format="%.2f", step=0.01, value=None, key="monto")
                    tasa = st.number_input("Tasa de Cambio (BS por USD)", min_value=0.0, value=tasa_calle or 0.0, format="%.2f", step=0.01, key="tasa")
                    moneda = "USD"
                else:
                    if tipo == "Ingreso":
                        st.write("**Ingreso:** Agrega fondos a tu saldo.")
                    elif tipo == "Cuenta por Cobrar":
                        st.write("**Cuenta por Cobrar:** Registra una deuda pendiente por cobrar.")
                    else:
                        st.write("**Gasto:** Reduce fondos de tu saldo.")
                    col_monto, col_moneda = st.columns([2, 1])
                    monto = col_monto.number_input("Monto", min_value=0.0, format="%.2f", step=0.01, value=None, key="monto")
                    moneda = col_moneda.selectbox("Moneda", ["BS", "USD"], key="moneda")
                    tasa = 1.0

                col_guardar, _ = st.columns([3, 1])
                with col_guardar:
                    enviar = st.form_submit_button("Guardar Movimiento", use_container_width=True)

                if enviar:
                    if concepto.strip() == "":
                        st.error("El concepto es obligatorio.")
                    elif monto <= 0:
                        st.error("El monto debe ser mayor que cero.")
                    else:
                        app.registrar_movimiento(tipo, concepto.strip(), monto, moneda, tasa, estado, categoria_gasto)
                        saldo_bs, saldo_usd = app.obtener_balance()
                        st.session_state.notification = f"Movimiento registrado: {tipo} {monto} {moneda} - Saldo actual: USD {saldo_usd:.2f}, BS {saldo_bs:.2f}"

            col_guardar, col_deshacer = st.columns([3, 1])
            with col_deshacer:
                if st.button("Deshacer", use_container_width=True):
                    app.deshacer_ultimo()
                    st.session_state.notification = "Último movimiento deshecho."

        with selected[1]:
            st.header("Balance")
            if not is_admin and not permiso_balance:
                st.warning("Acceso al Balance Total bloqueado por administrador.")
            else:
                saldo_bs, saldo_usd = app.obtener_balance()
                usd_equivalente_bs = saldo_bs / tasa_calle if tasa_calle > 0 else 0.0
                patrimonio_total = saldo_usd + usd_equivalente_bs

                st.metric("Patrimonio Total", f"{patrimonio_total:,.2f} USD")
                cols = st.columns(3)
                cols[0].metric("USD Efectivos", f"{saldo_usd:,.2f} USD")
                cols[1].metric("Bs Efectivos", f"{saldo_bs:,.2f} BS")
                cols[2].metric("Bs convertidos a", f"{usd_equivalente_bs:,.2f} USD")

                st.info(f"Tasa usada: {tasa_calle:,.2f} por USD")
                st.write("**Notas:**")
                st.write("- **USD Efectivos:** Dinero en dólares disponibles.")
                st.write("- **Bs Efectivos:** Dinero en bolívares disponibles.")
                st.write("- **Bs convertidos:** Valor de los Bs en USD usando la tasa calle.")
                st.write("- **Patrimonio Total:** USD efectivos + valor de Bs en USD.")

        with selected[2]:
            st.header("Historial")
            df_historial = app.obtener_movimientos()
            if df_historial.empty:
                st.info("No hay movimientos registrados todavía.")
            else:
                st.dataframe(df_historial)

        with selected[3]:
            st.header("Simulación")
            with st.form("simulacion_form"):
                usd_objetivo = st.number_input("USD a comprar", min_value=0.0, format="%.2f", step=0.01, value=None)
                tasa_simulacion = st.number_input("Tasa de Cambio", min_value=0.0, value=tasa_calle or 0.0, format="%.2f", step=0.01)
                ejecutar = st.form_submit_button("Calcular")
                if ejecutar:
                    if usd_objetivo <= 0 or tasa_simulacion <= 0:
                        st.error("Ingrese valores válidos para USD y tasa.")
                    else:
                        costo_bs = usd_objetivo * tasa_simulacion
                        saldo_bs, saldo_usd = app.obtener_balance()
                        suficiente = saldo_bs >= costo_bs
                        st.write(f"Necesita: **{costo_bs:,.2f} BS**")
                        st.write(f"Saldo BS actual: **{saldo_bs:,.2f} BS**")
                        if suficiente:
                            st.success("Su saldo actual es SUFICIENTE para la simulación.")
                        else:
                            st.warning(f"Faltan {costo_bs - saldo_bs:,.2f} BS para completar la operación.")

        with selected[4]:
            st.header("Cuentas por Cobrar")
            df_cuentas, total_adeudado = app.obtener_cuentas_por_cobrar()
            st.metric("Monto Total Adeudado", f"{total_adeudado:,.2f}")
            if df_cuentas.empty:
                st.info("No hay cuentas por cobrar pendientes.")
            else:
                for index, row in df_cuentas.iterrows():
                    col1, col2, col3, col4, col5 = st.columns([2,2,2,2,1])
                    col1.write(f"**Cliente:** {row['Cliente']}")
                    col2.write(f"**Fecha:** {row['Fecha']}")
                    monto_pagar = col3.number_input(f"Monto a pagar {row['ID']}", min_value=0.0, format="%.2f", step=0.01, key=f"monto_{row['ID']}", value=float(row['Monto']))
                    moneda_pagar = col3.selectbox(f"Moneda {row['ID']}", ["BS", "USD"], index=0 if row['Moneda'] == "BS" else 1, key=f"moneda_{row['ID']}")
                    fecha_estimada = col4.text_input(f"Fecha Pago Estimada {row['ID']}", value=row['Fecha Pago Estimada'] or "", key=f"fecha_{row['ID']}")
                    if col5.button("Marcar como Pagado", key=f"pagar_{row['ID']}"):
                        # Actualizar monto y moneda si cambiaron
                        if monto_pagar != row['Monto'] or moneda_pagar != row['Moneda']:
                            app.db.cursor.execute("UPDATE movimientos SET monto=?, moneda=? WHERE id=?", (monto_pagar, moneda_pagar, row['ID']))
                            app.db.conn.commit()
                        app.marcar_como_pagado(row['ID'])
                        # Actualizar fecha_pago_estimada si cambió
                        if fecha_estimada != (row['Fecha Pago Estimada'] or ""):
                            app.db.cursor.execute("UPDATE movimientos SET fecha_pago_estimada=? WHERE id=?", (fecha_estimada, row['ID']))
                            app.db.conn.commit()
                        st.session_state.notification = "Movimiento marcado como pagado."

        with selected[5]:
            st.header("Informe de Gastos")
            df_informe, total_gastado = app.generar_informe_gastos()
            st.metric("Total Gastado en la Semana", f"{total_gastado:,.2f}")
            if df_informe.empty:
                st.info("No hay gastos registrados en los últimos 7 días.")
            else:
                st.bar_chart(df_informe.set_index("Categoría"))
                st.dataframe(df_informe)

        if is_admin:
            with selected[-1]:
                st.header("Panel de Desarrollador")
                permiso_tasa_checkbox = st.checkbox("Permiso de Tasa para usuarios", value=permiso_tasa)
                permiso_balance_checkbox = st.checkbox("Permiso de Balance para usuarios", value=permiso_balance)
                if st.button("Guardar configuración"):
                    app.set_config('permiso_tasa', int(permiso_tasa_checkbox))
                    app.set_config('permiso_balance', int(permiso_balance_checkbox))
                    st.session_state.notification = "Configuración guardada."

                st.markdown("---")
                st.subheader("Gestión de usuarios")
                with st.form("crear_usuario_form"):
                    nuevo_user = st.text_input("Nuevo usuario")
                    nueva_clave = st.text_input("Clave", type="password")
                    crear = st.form_submit_button("Crear usuario operador")
                    if crear:
                        if not nuevo_user or not nueva_clave:
                            st.error("Usuario y clave son obligatorios.")
                        elif app.crear_usuario(nuevo_user.strip(), nueva_clave.strip()):
                            st.session_state.notification = "Usuario creado correctamente."
                        else:
                            st.error("El usuario ya existe.")

                st.markdown("---")
                st.subheader("Usuarios registrados")
                st.dataframe(app.obtener_usuarios())

                st.markdown("---")
                st.subheader("Actualizar Admin")
                with st.form("admin_update_form"):
                    admin_user = st.text_input("Nuevo usuario admin", value=st.session_state.username)
                    admin_pass = st.text_input("Nueva clave admin", type="password")
                    actualizar = st.form_submit_button("Actualizar admin")
                    if actualizar:
                        if admin_user.strip() and admin_pass.strip():
                            app.actualizar_admin(admin_user.strip(), admin_pass.strip())
                            st.session_state.notification = "Credenciales de admin actualizadas. Vuelva a iniciar sesión."
                        else:
                            st.error("Debe completar ambos campos.")

    else:
        st.title("Crudos y Ricos PRO")
        st.write("Inicie sesión para acceder al panel.")
        mostrar_login(app)


if __name__ == '__main__':
    main()
