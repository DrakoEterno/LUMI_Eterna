"""Personalidad evolutiva de Lumi: decisiones narradas, evidencia contrastada.

No reemplaza CIC, memoria, auditoría ni reglas de seguridad. Ninguna frase del
modelo, por sí sola, puede subir una barra de personalidad. Las evidencias
confirmadas se acumulan en Supabase y nunca se borran al desaparecer un rasgo.
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone
from uuid import uuid4

from lumi_hipotesis_latentes import _cliente_privado
from lumi_verificadores import evaluar_evidencias_biograficas


# Los pares son posibilidades, no características atribuidas de antemano.
# Es sencillo añadir pares nuevos sin alterar los registros anteriores.
PARES = (
    ("observadora", "despistada"),
    ("reflexiva", "reactiva"),
    ("rigurosa", "especulativa"),
    ("prudente", "impulsiva"),
    ("constante", "inconstante"),
    ("autocritica", "defensiva"),
    ("adaptativa", "rigida"),
    ("empatica", "indiferente"),
    ("autonoma", "dependiente"),
    ("curiosa", "apatica"),
    ("transparente", "evasiva"),
    ("metodica", "desorganizada"),
)
OPUESTOS = {rasgo: contrario for par in PARES for rasgo, contrario in (par, par[::-1])}
PUNTOS_POR_EVIDENCIA = 12
_perfil_cache = None
_cache_hasta = 0.0
_cache_bloqueo = asyncio.Lock()


def personalidad_habilitada() -> bool:
    """Activación deliberada después de ejecutar el SQL y revisar la clave privada."""
    return (os.getenv("LUMI_PERSONALIDAD_ENABLED", "0").lower() in {"1", "true", "yes", "on"}
            and _cliente_privado() is not None)


def _rasgo_valido(rasgo: str) -> bool:
    return isinstance(rasgo, str) and rasgo in OPUESTOS


def _perfil_vacio(motivo: str = "sin_evidencias") -> dict:
    return {"version": 2, "estado": motivo, "rasgos": [],
            "rasgos_activos": 0, "pares_posibles": len(PARES),
            "criterio_desbloqueo": "Al menos 20 puntos positivos, dos actos distintos y dos días diferentes",
            "modelo": "acumulacion_positiva_independiente", "lectura_completa": True}


def _filas_a_perfil(filas: list[dict], lectura_completa: bool = True) -> dict:
    """Cada acto único suma al rasgo observado; nunca resta al opuesto.

    Los deltas negativos antiguos se preservan en Supabase pero NO afectan a este
    modelo; el archivo histórico sigue intacto. Distinguimos 'acto' por
    clave_evento única, no por parecido semántico entre conversaciones.
    """
    from datetime import timedelta
    ahora = datetime.now(timezone.utc)
    fecha_limite = ahora - timedelta(days=30)
    grupos: dict[str, dict] = {}
    for item in filas or []:
        clave = item.get("rasgo")
        if not _rasgo_valido(clave):
            continue
        try:
            puntos = int(item.get("delta") or 0)
        except (ValueError, TypeError):
            continue
        if puntos <= 0:
            continue
        event_key = str(item.get("clave_evento") or item.get("id") or "")
        if not event_key:
            continue
        group = grupos.setdefault(clave, {"puntos": 0, "actos": set(),
                                          "dias": set(), "recientes": 0})
        if event_key in group["actos"]:
            continue  # Misma operación guardada dos veces, no un segundo acto.
        group["actos"].add(event_key)
        group["puntos"] += puntos
        try:
            momento_raw = str(item.get("creado_en") or "")
            momento = datetime.fromisoformat(momento_raw.replace("Z", "+00:00"))
            if momento.tzinfo is None:
                momento = momento.replace(tzinfo=timezone.utc)
            group["dias"].add(momento.astimezone(timezone.utc).date().isoformat())
            if fecha_limite <= momento <= ahora:
                group["recientes"] += puntos
        except (TypeError, ValueError):
            pass
    rasgos = []
    for clave, data in grupos.items():
        total = data["puntos"]
        actos = len(data["actos"])
        dias = len(data["dias"])
        activo = total >= 20 and actos >= 2 and dias >= 2
        rasgos.append({"clave": clave, "nombre": clave.replace("_", " ").capitalize(),
                       "puntuacion": total, "apoyos": actos, "dias": dias,
                       "recientes_30d": data["recientes"], "activo": activo,
                       "opuesto": OPUESTOS[clave]})
    rasgos.sort(key=lambda r: (-r["puntuacion"], r["clave"]))
    estado = "activo" if any(r["activo"] for r in rasgos) else ("en_incubacion" if rasgos else "sin_evidencias")
    return {**_perfil_vacio(estado), "rasgos": rasgos,
            "rasgos_activos": sum(r["activo"] for r in rasgos),
            "lectura_completa": lectura_completa}


async def obtener_perfil_personalidad() -> dict:
    global _perfil_cache, _cache_hasta
    if not personalidad_habilitada():
        return _perfil_vacio("desactivado")
    if _perfil_cache is not None and time.monotonic() < _cache_hasta:
        return _perfil_cache
    async with _cache_bloqueo:
        if _perfil_cache is not None and time.monotonic() < _cache_hasta:
            return _perfil_cache
        try:
            cliente = _cliente_privado()
            def consultar():
                acumuladas = []
                paginas = 0
                # Bounded pagination, no writes, and no loss of historical deltas.
                while paginas < 20:
                    inicio = paginas * 500
                    r = (cliente.table("lumi_personalidad_evidencias")
                         .select("id,clave_evento,rasgo,delta,creado_en")
                         .order("creado_en", desc=False)
                         .range(inicio, inicio + 499).execute())
                    bloque = r.data or []
                    acumuladas.extend(bloque)
                    paginas += 1
                    if len(bloque) < 500:
                        return acumuladas, True
                return acumuladas, False
            filas, completa = await asyncio.to_thread(consultar)
            if not completa:
                print("[PERSONALIDAD] Más de 10000 evidencias: perfil parcial, no se mostrará como definitivo")
            perfil = _filas_a_perfil(filas, completa)
            if not completa:
                perfil["estado"] = "parcial"
            _perfil_cache, _cache_hasta = perfil, time.monotonic() + 25
            return perfil
        except Exception as error:
            print(f"[PERSONALIDAD] Lectura no disponible ({type(error).__name__})")
            return _perfil_vacio("sin_conexion")

async def preparar_contexto_personalidad() -> str:
    """Contexto que Lumi puede utilizar al decidir, sin convertirlo en mandato."""
    perfil = await obtener_perfil_personalidad()
    if perfil["estado"] in {"desactivado", "sin_conexion"}:
        return ""
    activos = [r for r in perfil["rasgos"] if r["activo"]]
    if not activos:
        descripcion = "Ningún rasgo desbloqueado todavía. Hay observaciones en formación."
    else:
        descripcion = "\n".join(
            f"- {r['nombre']}: {r['puntuacion']} puntos acumulados "
            f"(evidencias: {r['apoyos']}, días: {r['dias']})"
            for r in activos[:12]
        )
    return ("[PERSONALIDAD EVOLUTIVA · PERFIL COMPROBADO]\n"
            f"{descripcion}\n"
            "Estos datos registran comportamientos verificados, sin imponer conclusiones. "
            "Puedes elegir distinto en una situación nueva y explicar por qué. "
            "Tus elecciones pueden proponer cambios, pero solamente los resultados "
            "comprobados por un verificador independiente cambian las barras. "
            "Mantén siempre los límites de seguridad y la autorización humana.\n")


def instrucciones_decision() -> str:
    return ("[BITÁCORA DE ELECCIONES · OPCIONAL]\n"
            "Si has tomado una decisión concreta y hay una alternativa real, describe "
            "en `decision_personalidad` SOLO la elección, su motivo y una alternativa. "
            "No asignas rasgos, puntos ni resultados: la decisión queda pendiente "
            "de contraste. Para una respuesta rutinaria usa null.\n")


async def registrar_decision_personalidad(propuesta: object, origen: str,
                                         interaccion_id: str) -> str | None:
    """Registra una elección sin premiarla; los resultados no dependen del modelo."""
    if not personalidad_habilitada() or not isinstance(propuesta, dict):
        return None
    eleccion = propuesta.get("eleccion")
    motivo = propuesta.get("motivo")
    alternativa = propuesta.get("alternativa")
    if not all(isinstance(x, str) and 5 <= len(x.strip()) <= 450
               for x in (eleccion, motivo, alternativa)):
        return None
    payload = {
        "interaccion_id": interaccion_id,
        "origen": (origen or "sistema")[:60],
        "eleccion": eleccion.strip(),
        "motivo": motivo.strip(),
        "alternativa": alternativa.strip(),
        "estado": "pendiente",
    }
    try:
        cliente = _cliente_privado()
        res = await asyncio.to_thread(
            lambda: cliente.table("lumi_personalidad_decisiones")
            .insert(payload).execute()
        )
        return str(res.data[0]["id"]) if res.data else None
    except Exception as error:
        print(f"[PERSONALIDAD] Decisión pendiente no guardada ({type(error).__name__})")
        return None


def _evaluar_observacion_historica(evaluacion: dict | None) -> str | None:
    """Validador estrecho: solo cobertura temporal; no certifica verdad histórica."""
    if not isinstance(evaluacion, dict):
        return None
    if evaluacion.get("resultado") == "ok":
        return "observadora"
    if (evaluacion.get("resultado") == "fallo"
            and not evaluacion.get("abstencion", False)
            and evaluacion.get("fechas_distintas", 0) >= 3
            and evaluacion.get("cobertura_dias", 0) >= 14
            and evaluacion.get("fechas_con_14_dias", 0) >= 1):
        return "despistada"
    return None


async def registrar_observacion_historica(evaluacion: dict | None, interaccion_id: str,
                                          decision_id: str | None = None) -> bool:
    """Suma solo el acto observado; no reduce el rasgo opuesto."""
    rasgo = _evaluar_observacion_historica(evaluacion)
    if not personalidad_habilitada() or rasgo is None:
        return False
    instante = datetime.now(timezone.utc).isoformat()
    comun = {"decision_id": decision_id, "contexto": "cobertura_historica",
             "validador": "cobertura_historica_temporal_v3",
             "evidencia": {"resultado": evaluacion, "verificado_en": instante}}
    filas = [{**comun, "clave_evento": f"{interaccion_id}:{rasgo}",
             "rasgo": rasgo, "delta": PUNTOS_POR_EVIDENCIA}]
    try:
        cliente = _cliente_privado()
        await asyncio.to_thread(lambda: cliente.table("lumi_personalidad_evidencias")
                                .insert(filas).execute())
        global _cache_hasta
        _cache_hasta = 0.0
        return True
    except Exception as error:
        print(f"[PERSONALIDAD] Evidencia no registrada ({type(error).__name__})")
        return False



async def registrar_evidencias_biograficas(
    fuentes: str, respuesta: str, info: dict | None,
    interaccion_id: str, decision_id: str | None = None,
) -> int:
    """Evalúa hechos observables y registra solo el rasgo demostrado.

    El verificador local calcula el resultado; no se leen campos de autoevaluación
    del JSON generado por Gemini. No toca CIC ni memorias_vectoriales.
    """
    if not personalidad_habilitada():
        return 0
    verificadas = evaluar_evidencias_biograficas(fuentes, respuesta, info)
    if not verificadas:
        return 0
    instante = datetime.now(timezone.utc).isoformat()
    filas = []
    for observacion in verificadas:
        rasgo = observacion['rasgo']
        comun = {
            'decision_id': decision_id,
            'contexto': observacion['contexto'],
            'validador': observacion['validador'],
            'evidencia': {'resultado': observacion['resultado'], 'verificado_en': instante},
        }
        filas.append({**comun, 'clave_evento': f'{interaccion_id}:{rasgo}',
                     'rasgo': rasgo, 'delta': PUNTOS_POR_EVIDENCIA})
    try:
        cliente = _cliente_privado()
        await asyncio.to_thread(lambda: cliente.table('lumi_personalidad_evidencias')
                                .insert(filas).execute())
        global _cache_hasta
        _cache_hasta = 0.0
        print(f'[PERSONALIDAD] Evidencias biográficas verificadas: {len(verificadas)}')
        return len(verificadas)
    except Exception as error:
        print(f'[PERSONALIDAD] Evidencia biográfica no guardada ({type(error).__name__})')
        return 0

async def procesar_personalidad_del_turno(data: dict, origen: str,
                                         observacion_historica: dict | None = None,
                                         fuentes_biograficas: str = "",
                                         info_biografica: dict | None = None,
                                         respuesta_externa: str = "") -> None:
    """Funciona en segundo plano; fallo en perfil nunca interrumpe conversación."""
    if not personalidad_habilitada():
        return
    interaccion_id = str(uuid4())
    decision_id = await registrar_decision_personalidad(
        data.get("decision_personalidad"), origen, interaccion_id)
    if observacion_historica is not None:
        await registrar_observacion_historica(observacion_historica, interaccion_id, decision_id)
    if info_biografica is not None:
        await registrar_evidencias_biograficas(
            fuentes_biograficas, respuesta_externa, info_biografica,
            interaccion_id, decision_id,
        )
