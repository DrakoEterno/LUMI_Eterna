"""Revisión biográfica por lotes para LUMI Eterna.

Lee memorias_vectoriales sin mutaciones. Selecciona fuentes con diversidad temporal,
limita el contexto y devuelve metadatos de cobertura. Ninguna autodescripción
cambia directamente rasgos; se reutilizan verificadores de personalidad/CIC.
"""
from __future__ import annotations

import asyncio
import os
import re
import unicodedata
from collections import defaultdict
from lumi_calidad_cognitiva import procedencia
from datetime import datetime, timezone

MAX_REGISTROS = 8000
PAGINA = 200
MAX_REFERENCIAS = 42
PALABRAS_HITO = (
    'decid', 'aprend', 'cambi', 'correg', 'error', 'acuerd', 'desacuerd',
    'criterio', 'conclusion', 'prueba', 'autonom', 'memoria', 'personalidad',
    'nacim', '10 de septiembre', 'sostengo sin soltar', 'evoluc', 'compromis',
)


def _normalizar(texto: str) -> str:
    return unicodedata.normalize('NFKD', texto.lower()).encode('ascii', 'ignore').decode()


def pide_revision_biografica(texto: str) -> bool:
    plano = _normalizar(texto or '')
    return bool(re.search(
        r'\b(revision biografica|repasa (?:nuestra|tu) historia|'
        r'revisa (?:tus|las) memorias(?: vectoriales)?|'
        r'ranking (?:de )?(?:los )?(?:hitos|recuerdos)|'
        r'hitos mas constructivos|recorre (?:tus|las) memorias|'
        r'reflexiona (?:sobre|acerca de) (?:tus|nuestras) memorias|'
        r'refresca (?:tu|la) memoria|revisa tu historia)\b', plano
    ))


def _fecha(fila):
    try:
        val = str(fila.get('created_at') or '').replace('Z', '+00:00')
        dt = datetime.fromisoformat(val)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _seleccionar(filas: list[dict], objetivo: int = MAX_REFERENCIAS) -> list[dict]:
    """Distribuye referencias por mes y prioriza cambios y decisiones explícitos."""
    meses = defaultdict(list)
    for fila in filas:
        fecha = _fecha(fila)
        if fecha and isinstance(fila.get('contenido'), str) and fila.get('id'):
            meses[fecha.strftime('%Y-%m')].append(fila)
    if not meses:
        return []
    def puntuacion(fila):
        texto = _normalizar(str(fila.get('contenido') or ''))[:2400]
        return sum(1 for palabra in PALABRAS_HITO if palabra in texto)
    seleccion = {}
    def guardar(fila):
        seleccion[str(fila['id'])] = fila
    # Extremos temporales para cobertura; documentos constructivos para relevancia.
    for mes in sorted(meses):
        grupo = meses[mes]
        for fila in (grupo[0], grupo[-1], max(grupo, key=puntuacion)):
            guardar(fila)
    if len(seleccion) > objetivo:
        # En periodos de muchos años, conservar diversidad entre meses.
        orden = sorted(seleccion.values(), key=lambda f: _fecha(f))
        paso = max(1, len(orden) // objetivo)
        return orden[::paso][:objetivo]
    candidatos = sorted(filas, key=lambda f: (puntuacion(f), str(f.get('created_at') or '')), reverse=True)
    for fila in candidatos:
        if len(seleccion) >= objetivo:
            break
        if fila.get('id') and _fecha(fila) and isinstance(fila.get('contenido'), str):
            guardar(fila)
    return sorted(seleccion.values(), key=lambda f: _fecha(f))


async def revisar_supabase(cliente, *, timeout_s: float = 50.0,
                           max_registros: int = MAX_REGISTROS) -> tuple[str, dict]:
    """Recorre hasta max_registros con paginación; si falla, informa la cobertura real.

    No se almacenan resúmenes ni se hacen escrituras. No dar por completa una
    revisión truncada, aunque la última página parezca final.
    """
    max_registros = max(PAGINA, min(max_registros, MAX_REGISTROS))
    filas, errores, completa = [], 0, False
    inicio = asyncio.get_running_loop().time()
    while len(filas) < max_registros:
        offset = len(filas)
        cantidad = min(PAGINA, max_registros - offset)
        if asyncio.get_running_loop().time() - inicio > timeout_s:
            errores += 1
            break
        try:
            def obtener():
                return (cliente.table('memorias_vectoriales')
                        .select('id,created_at,contenido,origen')
                        .order('created_at', desc=False)
                        .range(offset, offset + cantidad - 1).execute())
            respuesta = await asyncio.wait_for(asyncio.to_thread(obtener), timeout=min(5, timeout_s))
            pagina = list(getattr(respuesta, 'data', None) or [])
            filas.extend(pagina)
            if len(pagina) < cantidad:
                completa = True
                break
        except Exception as exc:
            errores += 1
            print(f'[BIOGRAFIA] Fallo de lectura lote={offset}: {type(exc).__name__}')
            break
    # Si alcanzó el límite exacto no se asume completitud.
    elegidos = _seleccionar(filas)
    info = {'leidos': len(filas), 'mostrados': len(elegidos),
            'completa': completa, 'errores': errores,
            'meses': len({_fecha(f).strftime('%Y-%m') for f in filas if _fecha(f)})}
    if not elegidos:
        return ('[REVISION BIOGRAFICA NO DISPONIBLE: no hay registros verificables. '
                'No afirmes haber revisado Supabase.]', info)
    bloques = []
    for fila in elegidos:
        dt = _fecha(fila)
        if not dt:
            continue
        fecha_bd = dt.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        contenido = re.sub(r'[\x00-\x1f]+', ' ', fila['contenido']).strip()[:520]
        tipo_doc = procedencia(fila.get('origen'), contenido)
        bloques.append(f"[Fecha BD: {fecha_bd}] [id={fila['id']}] [tipo={tipo_doc}] {contenido}")
    aviso = ('REVISION BIOGRAFICA VERIFICABLE (FUENTES DE SUPABASE). '
             f"Registros examinados: {info['leidos']}; meses detectados: {info['meses']}; "
             f"fuentes seleccionadas: {len(bloques)}; revisión completa: {'sí' if completa else 'NO'}; "
             f"errores de lectura: {errores}. "
             'Se muestran extractos, no todos los contenidos ni todas las experiencias. '
             'No atribuyas a los recuerdos hechos que no consten en ellos. '
             'No confundas la narración interna guardada con evidencia externa. '
             'Al reflexionar, distingue observación, interpretación y duda. '
             'Puedes proponer criterios CIC o decisiones concretas según los contratos ya existentes, '
             'pero no declares comprobado un rasgo por tu propia reflexión. '
             'Para hitos, cita los IDs y fechas verificables. Si faltan fuentes, reconócelo.')
    return '[' + aviso + ']\n' + '\n---\n'.join(bloques), info
