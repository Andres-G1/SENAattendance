from collections import defaultdict
from sqlmodel import Session, select
from models.model import Asistencia, EstadoAsistencia


def calcular_estado(session: Session, id_apr: int, id_fic: int) -> dict:
    registros = session.exec(
        select(Asistencia)
        .where(
            Asistencia.Id_Apr == id_apr,
            Asistencia.Id_Fic == id_fic
        )
        .order_by(Asistencia.Fec_Asi)
    ).all()

    fallas = [r for r in registros if r.Es_Asi == EstadoAsistencia.falla]
    excusas = sum(1 for r in registros if r.Es_Asi == EstadoAsistencia.excusa)

    # El acumulado baja si una falla pasa a ser excusa (cada clase es una falla)
    acumulado = len(fallas)
    fechas_fallas = sorted(r.Fec_Asi for r in fallas)
    ultima_falla = fechas_fallas[-1] if fechas_fallas else None

    dias = defaultdict(list)
    for r in registros:
        dias[r.Fec_Asi].append(r.Es_Asi)

    # Racha por días: un día cuenta si perdió todas sus clases
    racha = 0
    fechas_racha = []
    for fecha in sorted(dias):
        dia_perdido = all(e == EstadoAsistencia.falla for e in dias[fecha])
        if dia_perdido:
            racha += 1
            fechas_racha.extend([fecha] * len(dias[fecha]))
        else:
            racha = 0
            fechas_racha = []

    racha_desde = fechas_racha[0] if fechas_racha else None

    if acumulado >= 5:
        semaforo = "ROJO"
    elif acumulado == 4:
        semaforo = "AMARILLO"
    else:
        semaforo = "VERDE"

    return {
        "acumulado": acumulado,
        "fallas_brutas": acumulado,
        "excusas": excusas,
        "fechas_fallas": fechas_fallas,
        "ultima_falla": ultima_falla,
        "racha_dias": racha,
        "fechas_racha": fechas_racha,
        "racha_desde": racha_desde,
        "semaforo": semaforo,
        "riesgo_acumulado": acumulado == 4,
        "riesgo_racha": racha == 2,
        "deserta_por_acumulado": acumulado == 5,
        "deserta_por_racha": racha == 3,
    }