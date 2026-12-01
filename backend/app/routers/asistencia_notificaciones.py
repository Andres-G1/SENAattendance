import os
import time
import threading
from datetime import date
from fastapi import BackgroundTasks
from sqlmodel import Session, select
from correo import enviar_email

from models.model import (
    Notificacion,
    Aprendiz,
    Fichas,
    Administrador,
    TipoNotificacion,
)

# Configuración del servidor de correo desde variables de entorno
SMTP_HOST = os.getenv("SMTP_HOST")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")

# Un solo correo a la vez en todo el proceso
_lock_correo = threading.Lock()


def enviar_correo(destinatario: str, asunto: str, cuerpo: str):
    """Envía un correo a la vez, con 2 s de espera para evitar bloqueos por ráfaga."""
    if not destinatario:
        return
    with _lock_correo:
        try:
            time.sleep(2)
            enviar_email(destinatario, asunto, cuerpo)
        except Exception as e:
            print(f"Error crítico enviando correo hacia {destinatario}: {e}")


def _ya_notificado(
    session: Session,
    id_apr: int,
    id_fic: int,
    tipo: TipoNotificacion,
    desde: date,
) -> bool:
    """True si ya existe una notificación de este tipo dentro del episodio actual."""
    if desde is None:
        return False
    existe = session.exec(
        select(Notificacion.Id_Not).where(
            Notificacion.Id_Apr == id_apr,
            Notificacion.Id_Fic == id_fic,
            Notificacion.Tip_Not == tipo,
            Notificacion.Fec_Not >= desde,
        )
    ).first()
    return existe is not None


def _registrar_y_enviar(
    session: Session,
    background: BackgroundTasks,
    aprendiz: Aprendiz,
    ficha: Fichas,
    tipo: TipoNotificacion,
    asunto: str,
    cuerpo: str,
):
    session.add(Notificacion(
        Asu_Not=asunto, Men_Not=cuerpo, Fec_Not=date.today(),
        Id_Apr=aprendiz.Id_Apr, Id_Fic=ficha.Id_Fic, Tip_Not=tipo,
    ))
    session.commit()
    background.add_task(enviar_correo, aprendiz.Cor_Apr, asunto, cuerpo)


def evaluar_y_notificar(
    session: Session,
    background: BackgroundTasks,
    aprendiz: Aprendiz,
    ficha: Fichas,
    estado: dict,
):
    """
    Avisos por episodio:
    - Racha: aviso a los 2 días, alerta a los 3. Si la racha vuelve a 0, se reinicia.
    - Acumulado: aviso a las 4 fallas, alerta a las 5. Si baja (excusa) y vuelve a subir, se reinicia.
    """
    id_apr, id_fic = aprendiz.Id_Apr, ficha.Id_Fic
    datos = (
        f"El aprendiz {aprendiz.Nom_Apr} {aprendiz.Ape_Apr} "
        f"(documento {aprendiz.Num_ide_Apr}, ficha {ficha.Num_Fic})"
    )

    racha = estado["racha_dias"]
    racha_desde = estado["racha_desde"]
    fechas_racha = ", ".join(str(f) for f in estado["fechas_racha"])

    acumulado = estado["acumulado"]
    ultima_falla = estado["ultima_falla"]
    fechas_fallas = ", ".join(str(f) for f in estado["fechas_fallas"])

    # =========================================================================
    # 1. RACHA — AVISO PREVENTIVO (2 días seguidos)
    # =========================================================================
    if racha == 2:
        tipo = TipoNotificacion.riesgo_racha
        if not _ya_notificado(session, id_apr, id_fic, tipo, racha_desde):
            asunto = "Aviso: riesgo de deserción por inasistencia consecutiva"
            cuerpo = (
                f"{datos} lleva {racha} días seguidos sin asistir. "
                f"Un día más completa 3 días consecutivos.\n\n"
                f"Fechas de las fallas: {fechas_racha}."
            )
            _registrar_y_enviar(session, background, aprendiz, ficha, tipo, asunto, cuerpo)

    # =========================================================================
    # 2. RACHA — ALERTA (3 días seguidos)
    # =========================================================================
    if racha == 3:
        tipo = TipoNotificacion.desercion
        if not _ya_notificado(session, id_apr, id_fic, tipo, racha_desde):
            asunto = "Alerta: posible deserción por inasistencia consecutiva"
            cuerpo = (
                f"{datos} lleva exactamente {racha} días seguidos sin asistir (Fallas).\n\n"
                f"Fechas de las fallas consecutivas: {fechas_racha}."
            )
            _registrar_y_enviar(session, background, aprendiz, ficha, tipo, asunto, cuerpo)

    # =========================================================================
    # 3. ACUMULADO — AVISO PREVENTIVO (4 fallas)
    # =========================================================================
    if acumulado == 4:
        tipo = TipoNotificacion.riesgo_acumulado
        if not _ya_notificado(session, id_apr, id_fic, tipo, ultima_falla):
            asunto = "Aviso: riesgo de deserción por fallas acumuladas"
            cuerpo = (
                f"{datos} presenta un acumulado actual de {acumulado} fallas. "
                f"Una falla más completa 5 fallas acumuladas.\n\n"
                f"Fechas de las fallas registradas: {fechas_fallas}."
            )
            _registrar_y_enviar(session, background, aprendiz, ficha, tipo, asunto, cuerpo)

    # =========================================================================
    # 4. ACUMULADO — ALERTA (5 fallas)
    # =========================================================================
    if acumulado == 5:
        tipo = TipoNotificacion.advertencia
        if not _ya_notificado(session, id_apr, id_fic, tipo, ultima_falla):
            asunto = "Alerta: posible deserción por fallas acumuladas"
            cuerpo = (
                f"{datos} presenta un acumulado actual de {acumulado} fallas en el semestre.\n\n"
                f"Fechas de las fallas registradas: {fechas_fallas}."
            )
            _registrar_y_enviar(session, background, aprendiz, ficha, tipo, asunto, cuerpo)


def notificar_lista_no_llamada(
    session: Session,
    background: BackgroundTasks,
    ficha: Fichas,
    id_ins: int,
    id_ra: int,
    dia,
    fecha: date,
):
    """Notifica individualmente a los coordinadores espaciando los correos."""
    coordinadores = session.exec(
        select(Administrador).where(Administrador.Es_Adm == True)
    ).all()

    asunto = f"Instructor no registró asistencia — Ficha {ficha.Num_Fic}"
    cuerpo = (
        f"El instructor (id {id_ins}) no registró asistencia para el "
        f"resultado de aprendizaje (id {id_ra}) de la ficha {ficha.Num_Fic} "
        f"el día {dia.value} ({fecha})."
    )

    for coordinador in coordinadores:
        session.add(Notificacion(
            Asu_Not=asunto,
            Men_Not=cuerpo,
            Fec_Not=fecha,
            Id_Adm=coordinador.Id_Adm,
            Id_Fic=ficha.Id_Fic,
            Tip_Not=TipoNotificacion.sin_lista,
        ))
    session.commit()

    for coordinador in coordinadores:
        background.add_task(enviar_correo, coordinador.Cor_Adm, asunto, cuerpo)