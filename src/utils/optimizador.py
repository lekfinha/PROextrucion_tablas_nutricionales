"""
Optimizador de fórmulas (estilo Solver) — Python puro, sin numpy/scipy.

(El ejecutable se compila con --exclude-module scipy/numpy, por lo que el motor
no puede depender de ellos.)

Problema
--------
Dada una receta (componentes con su %), ajustar los % de los componentes no
bloqueados para cumplir metas nutricionales por 100 g de producto final, con:
  • Σ % = 100 exactamente,
  • mín_i ≤ %_i ≤ máx_i (los bloqueados quedan fijos),
  • el menor cambio posible respecto a la receta original (mínimos cuadrados).

El nutriente final es   N = raw / (1 − max(0, M)),   con
    raw = Σ p_i·a_i      (p_i = %_i/100, a_i = valor del componente por 100 g)
    M   = Σ p_i·h_i − H  (merma; h_i humedad del componente, H humedad final)
que NO es lineal en los %. Pero dentro de cada régimen sí lo es:
    • sin merma (M ≤ 0):  N = raw                → raw − T ≶ 0
    • con merma (M ≥ 0):  N = raw/(1−M)          → raw − T(1−M) ≶ 0,
                                                    afín en los %
Se resuelve cada régimen por separado (la restricción del régimen entra como
condición dura) y se elige el mejor.

Método (por régimen)
--------------------
 1. LP (símplex de dos fases): minimiza la suma de brechas normalizadas de las
    metas. Si es 0, las metas son alcanzables; si no, es el mejor compromiso.
 2. Dykstra: proyecta la receta original sobre la región (relajada por las
    brechas del paso 1) → el punto válido más cercano = cambios más suaves.
    La última proyección de cada barrido es sobre {Σ=100, límites}, por lo que
    la suma y los límites se cumplen estrictamente.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.utils.matriz_nutricional import calcular

INF = float("inf")
MERMA_MAX = 0.95        # merma ≥ 1 es físicamente imposible; se deja holgura
MARGEN_REL = 1e-5       # las metas ≤ / ≥ se buscan 0.001% por dentro del valor
                        # exacto, para que no queden "justo en el borde" (un
                        # sello se activa con ≥ 4: 4.0000001 vs 3.9999999)
DECIMALES_PCT = 6


@dataclass
class Meta:
    clave: str          # clave de nutriente (p. ej. "sodio_mg", "micro_3")
    condicion: str      # "<=", ">=" o "="
    valor: float        # objetivo por 100 g de producto


# ══════════════════════════════════════════════════════════════════════════════
# Programación lineal: símplex de dos fases (regla de Bland), denso
# ══════════════════════════════════════════════════════════════════════════════

def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _pivot(T, R, basis, r, j):
    piv = T[r][j]
    fila = [v / piv for v in T[r]]
    T[r] = fila
    for i in range(len(T)):
        if i != r:
            f = T[i][j]
            if f != 0.0:
                T[i] = [a - f * b for a, b in zip(T[i], fila)]
    f = R[j]
    if f != 0.0:
        R[:] = [a - f * b for a, b in zip(R, fila)]
    basis[r] = j


def _costos_reducidos(T, basis, cost):
    R = list(cost) + [0.0]
    for i, b in enumerate(basis):
        cb = cost[b]
        if cb != 0.0:
            R = [a - cb * v for a, v in zip(R, T[i])]
    return R


def _simplex(T, R, basis, n_permitidas, tol=1e-9, max_iter=20000):
    for _ in range(max_iter):
        j = next((k for k in range(n_permitidas) if R[k] < -tol), None)
        if j is None:
            return "optimal"
        mejor = None
        for i in range(len(T)):
            if T[i][j] > tol:
                ratio = T[i][-1] / T[i][j]
                if (mejor is None or ratio < mejor[0] - 1e-12
                        or (abs(ratio - mejor[0]) <= 1e-12
                            and basis[i] < basis[mejor[1]])):
                    mejor = (ratio, i)
        if mejor is None:
            return "unbounded"
        _pivot(T, R, basis, mejor[1], j)
    return "iteration_limit"


def _lp_min(c, A_ub, b_ub, A_eq, b_eq, lo, hi):
    """
    min c·x   s.t.  A_ub x ≤ b_ub,  A_eq x = b_eq,  lo ≤ x ≤ hi (hi puede ser inf)
    Retorna (estado, x) con estado "optimal" | "infeasible" | "unbounded".
    """
    n = len(c)
    filas = []   # (coef sobre y, rhs, es_igualdad)  con y = x − lo ≥ 0
    for a, b in zip(A_ub, b_ub):
        filas.append((a, b - _dot(a, lo), False))
    for i in range(n):
        if hi[i] < INF:
            a = [0.0] * n
            a[i] = 1.0
            filas.append((a, hi[i] - lo[i], False))
    for a, b in zip(A_eq, b_eq):
        filas.append((a, b - _dot(a, lo), True))

    m = len(filas)
    n_hol = sum(1 for f in filas if not f[2])
    signos = [(-1.0 if f[1] < 0 else 1.0) for f in filas]
    necesita_art = [f[2] or s < 0 for f, s in zip(filas, signos)]
    n_art = sum(necesita_art)
    art0 = n + n_hol

    T, basis = [], []
    ih = ia = 0
    for r, (a, b, es_eq) in enumerate(filas):
        s = signos[r]
        fila = [s * v for v in a] + [0.0] * (n_hol + n_art) + [s * b]
        col_hol = None
        if not es_eq:
            col_hol = n + ih
            fila[col_hol] = s
            ih += 1
        if necesita_art[r]:
            fila[art0 + ia] = 1.0
            basis.append(art0 + ia)
            ia += 1
        else:
            basis.append(col_hol)
        T.append(fila)

    # Fase 1: minimizar la suma de artificiales
    if n_art:
        cost1 = [0.0] * art0 + [1.0] * n_art
        R = _costos_reducidos(T, basis, cost1)
        _simplex(T, R, basis, art0 + n_art)
        if -R[-1] > 1e-7:
            return "infeasible", None
        for r in range(m):               # sacar artificiales de la base
            if basis[r] >= art0:
                for j in range(art0):
                    if abs(T[r][j]) > 1e-9:
                        _pivot(T, R, basis, r, j)
                        break

    # Fase 2
    cost2 = list(c) + [0.0] * (n_hol + n_art)
    R = _costos_reducidos(T, basis, cost2)
    est = _simplex(T, R, basis, art0)
    if est == "unbounded":
        return "unbounded", None
    y = [0.0] * n
    for r, b in enumerate(basis):
        if b < n:
            y[b] = T[r][-1]
    return "optimal", [l + v for l, v in zip(lo, y)]


# ══════════════════════════════════════════════════════════════════════════════
# Proyecciones y solver de mínima distancia al poliedro
# ══════════════════════════════════════════════════════════════════════════════

def _proyectar_caja_suma(y, lo, hi, S):
    """Proyección euclídea sobre {x : Σx = S, lo ≤ x ≤ hi}: x = clip(y − τ)."""
    n = len(y)

    def suma(tau):
        return sum(min(max(y[i] - tau, lo[i]), hi[i]) for i in range(n))

    a = min(y[i] - hi[i] for i in range(n))
    b = max(y[i] - lo[i] for i in range(n))
    for _ in range(64):
        mid = 0.5 * (a + b)
        if suma(mid) > S:
            a = mid
        else:
            b = mid
    tau = 0.5 * (a + b)
    return [min(max(y[i] - tau, lo[i]), hi[i]) for i in range(n)]


def _proyectar_semiespacio(y, coef, rhs):
    viol = _dot(coef, y) - rhs
    if viol <= 0.0:
        return y
    n2 = _dot(coef, coef)
    if n2 < 1e-18:
        return y
    k = viol / n2
    return [yi - k * ci for yi, ci in zip(y, coef)]


def _dykstra(x0, semis, lo, hi, S, max_iter=10000, tol=1e-14):
    """Proyección de x0 sobre la intersección de semiespacios + {Σ=S, lo≤x≤hi}
    via algoritmo de Dykstra (convergencia garantizada al punto más cercano).
    """
    n = len(x0)
    n_sets = len(semis) + 1          # la última = {Σ=S, lo≤x≤hi}
    inc = [[0.0] * n for _ in range(n_sets)]
    x = list(x0)

    for _ in range(max_iter):
        x_ant = x
        for k in range(n_sets):
            y = [xi + ii for xi, ii in zip(x, inc[k])]
            if k < len(semis):
                xn = _proyectar_semiespacio(y, *semis[k])
            else:
                xn = _proyectar_caja_suma(y, lo, hi, S)
            inc[k] = [a - b for a, b in zip(y, xn)]
            x = xn

        if max(abs(a - b) for a, b in zip(x, x_ant)) < tol:
            break
    return x


def _gauss_elim(M):
    """Eliminación gaussiana con pivoteo parcial in-place."""
    rows = len(M)
    if rows == 0:
        return
    cols = len(M[0]) - 1
    rank = 0
    for col in range(min(rows, cols)):
        pivot = max(range(rank, rows), key=lambda r: abs(M[r][col]))
        if abs(M[pivot][col]) < 1e-14:
            continue
        M[rank], M[pivot] = M[pivot], M[rank]
        p = M[rank][col]
        M[rank] = [v / p for v in M[rank]]
        for r in range(rows):
            if r != rank and abs(M[r][col]) > 1e-14:
                f = M[r][col]
                M[r] = [a - f * b for a, b in zip(M[r], M[rank])]
        rank += 1


def _min_dist_poliedro(x0, semis, lo, hi, S):
    """Proyección de x0 sobre P = {c_i·x ≤ r_i, Σx=S, lo≤x≤hi}.
    
    Estrategia en dos pasos:
    1. Dykstra: obtiene un candidato con convergencia garantizada.
    2. KKT analítico: dado el conjunto activo de Dykstra, resuelve el sistema
       de ecuaciones KKT exactamente para los semiespacios activos como
       igualdades, luego proyecta sobre la caja.  Elegimos el mejor resultado.
    
    Esto asegura convergencia incluso cuando Dykstra es lento (ángulo pequeño).
    """
    n = len(x0)

    # Paso 1: Dykstra
    x_dk = _dykstra(x0, semis, lo, hi, S)

    if not semis:
        return x_dk

    best_x = x_dk
    best_dist = sum((a - b) ** 2 for a, b in zip(x_dk, x0))

    # Paso 2: Para cada subconjunto de semiespacios activos en x_dk,
    # resolver KKT exacto.  Solo probamos los semiespacios individuales
    # y el conjunto activo completo (evitar 2^k subconjuntos).
    tol_act = 1e-5
    active_idx = [i for i, (c, r) in enumerate(semis)
                  if _dot(c, x_dk) >= r - tol_act * max(1.0, abs(r))]

    candidate_subsets = [active_idx[:k+1] for k in range(len(active_idx))]
    if len(active_idx) > 1:
        candidate_subsets.append(active_idx)

    for subset in candidate_subsets:
        if not subset:
            continue
        act_c = [semis[i][0] for i in subset]
        act_r = [semis[i][1] for i in subset]
        k = len(act_c)

        # KKT: min ‖x-x0‖² s.t. c_i·x = r_i, Σx = S
        # Lagrangiano: x = x0 - Σλ_i·c_i - μ·1
        # Sistema (k+1)×(k+1): [ C·Cᵀ  C·1 ] [λ]   [C·x0 - r]
        #                       [ 1·Cᵀ  n   ] [μ] = [Σx0 - S  ]
        sys_A = []
        for i in range(k):
            row = [_dot(act_c[i], act_c[j]) for j in range(k)]
            row.append(sum(act_c[i]))
            row.append(_dot(act_c[i], x0) - act_r[i])
            sys_A.append(row)
        last = [sum(act_c[j]) for j in range(k)]
        last.append(float(n))
        last.append(sum(x0) - S)
        sys_A.append(last)

        _gauss_elim(sys_A)
        lam = [sys_A[i][-1] for i in range(k)]
        mu = sys_A[k][-1] if len(sys_A) > k else 0.0

        # x_kkt = x0 - Σλ_i·c_i - μ·1
        x_kkt = list(x0)
        for i, ci in enumerate(act_c):
            x_kkt = [xj - lam[i] * cij for xj, cij in zip(x_kkt, ci)]
        x_kkt = [xj - mu for xj in x_kkt]

        # Proyectar sobre la caja (puede que KKT sin caja viole bounds)
        x_kkt = _proyectar_caja_suma(x_kkt, lo, hi, S)

        # Verificar factibilidad
        ok = all(_dot(c, x_kkt) <= r + 1e-6 * max(1.0, abs(r))
                 for c, r in semis)
        if ok:
            dist = sum((a - b) ** 2 for a, b in zip(x_kkt, x0))
            if dist < best_dist:
                best_dist = dist
                best_x = x_kkt

    return best_x


# ══════════════════════════════════════════════════════════════════════════════
# Armado del problema por régimen
# ══════════════════════════════════════════════════════════════════════════════

def _objetivo_efectivo(meta: Meta) -> float:
    margen = MARGEN_REL * abs(meta.valor)
    if meta.condicion == "<=":
        return meta.valor - margen
    if meta.condicion == ">=":
        return meta.valor + margen
    return meta.valor


def _escala(meta: Meta, a: list[float]) -> float:
    """Normaliza brechas de nutrientes con unidades muy distintas (mg vs g)."""
    ref = sum(abs(v) for v in a) / max(len(a), 1)
    return max(abs(meta.valor), 0.05 * ref, 1e-6)


def _filas_regimen(datos, metas, H, regimen):
    """
    Retorna (duras, blandas):
      duras:   [(coef, rhs)]                coef·x ≤ rhs   (x en %, 0–100)
      blandas: [(coef, rhs, condicion, escala)]  coef·x {≤,≥,=} rhs
    """
    hum = datos["humedades"]
    con_merma = regimen == "con_merma"
    if con_merma:
        duras = [([-h / 100.0 for h in hum], -H),                     # M ≥ 0
                 ([h / 100.0 for h in hum], H + MERMA_MAX)]           # M ≤ máx
    else:
        duras = [([h / 100.0 for h in hum], H)]                       # M ≤ 0
    blandas = []
    for m in metas:
        a = datos["coef"][m.clave]
        T = _objetivo_efectivo(m)
        if con_merma:
            coef = [(ai + T * hi) / 100.0 for ai, hi in zip(a, hum)]
            rhs = T * (1.0 + H)
        else:
            coef = [ai / 100.0 for ai in a]
            rhs = T
        blandas.append((coef, rhs, m.condicion, _escala(m, a)))
    return duras, blandas


def _resolver_regimen(datos, metas, H, regimen, lo, hi, x0, con_dykstra):
    n = len(x0)
    g = len(metas)
    duras, blandas = _filas_regimen(datos, metas, H, regimen)

    A_ub, b_ub = [], []
    for coef, rhs in duras:
        A_ub.append(list(coef) + [0.0] * g)
        b_ub.append(rhs)
    for j, (coef, rhs, cond, sc) in enumerate(blandas):
        cn = [v / sc for v in coef]
        rn = rhs / sc
        e = [0.0] * g
        e[j] = -1.0
        if cond in ("<=", "="):
            A_ub.append(cn + e)
            b_ub.append(rn)
        if cond in (">=", "="):
            A_ub.append([-v for v in cn] + e)
            b_ub.append(-rn)

    est, sol = _lp_min([0.0] * n + [1.0] * g, A_ub, b_ub,
                       [[1.0] * n + [0.0] * g], [100.0],
                       list(lo) + [0.0] * g, list(hi) + [INF] * g)
    if est != "optimal":
        return None
    x_lp = sol[:n]
    holguras = [max(0.0, s) for s in sol[n:]]
    s_total = sum(holguras)
    if s_total < 1e-9:
        s_total = 0.0
        holguras = [0.0] * g

    x = x_lp
    if con_dykstra:
        semis = [(list(c), r) for c, r in duras]
        for (coef, rhs, cond, sc), s in zip(blandas, holguras):
            rel = sc * (s * (1.0 + 1e-6) + 1e-9)
            if cond in ("<=", "="):
                semis.append((list(coef), rhs + rel))
            if cond in (">=", "="):
                semis.append(([-v for v in coef], -rhs + rel))
        xd = _min_dist_poliedro(x0, semis, lo, hi, 100.0)
        ok = all(_dot(c, xd) - r <= 1e-6 * max(1.0, abs(r)) for c, r in semis)
        if ok:
            x = xd
    dist = sum((a - b) ** 2 for a, b in zip(x, x0))
    return {"x": x, "s_total": s_total, "dist": dist, "regimen": regimen}


def _mejor_candidato(datos, metas, H, lo, hi, x0, con_dykstra):
    cands = []
    for reg in ("con_merma", "sin_merma"):
        r = _resolver_regimen(datos, metas, H, reg, lo, hi, x0, con_dykstra)
        if r is not None:
            cands.append(r)
    if not cands:
        return None
    return min(cands, key=lambda r: (round(r["s_total"], 9), r["dist"]))


# ══════════════════════════════════════════════════════════════════════════════
# API pública
# ══════════════════════════════════════════════════════════════════════════════

def _cumple(meta: Meta, valor: float, scale: float) -> bool:
    if meta.condicion == "<=":
        return valor <= meta.valor + 1e-9 + 1e-7 * abs(meta.valor)
    if meta.condicion == ">=":
        return valor >= meta.valor - 1e-9 - 1e-7 * abs(meta.valor)
    return abs(valor - meta.valor) <= 1e-4 * scale + 1e-9


def _redondear_receta(x, lo, hi):
    x = [round(v, DECIMALES_PCT) for v in x]
    diff = round(100.0 - sum(x), DECIMALES_PCT)
    if abs(diff) > 0:
        libres = [i for i in range(len(x)) if hi[i] > lo[i]]
        if libres:
            i = max(libres, key=lambda k: (hi[k] - x[k]) if diff > 0 else (x[k] - lo[k]))
            x[i] = round(min(max(x[i] + diff, lo[i]), hi[i]), DECIMALES_PCT)
    return x


def _simbolo(c):
    return {"<=": "≤", ">=": "≥", "=": "="}[c]


def optimizar(datos: dict, bloqueados: list[bool], minimos: list[float],
              maximos: list[float], metas: list[Meta],
              humedad_final: float) -> dict:
    """
    datos: salida de matriz_nutricional.cargar_datos(); los demás parámetros van
    alineados con datos["columnas"]. Porcentajes en 0–100; humedad_final como
    fracción.

    Retorna un dict con:
      error:      str | None   (no se pudo producir ninguna receta válida)
      factible:   bool         (todas las metas se cumplen)
      pcts, pcts_antes: listas alineadas con datos["columnas"]
      metas:      [{clave, etiqueta, condicion, objetivo, antes, despues,
                    cumple, mejor_posible}]
      nutrientes: [{clave, etiqueta, antes, despues}]  (todos los nutrientes)
      mensajes:   [str]
      factor_antes, factor_despues
    """
    n = len(datos["columnas"])
    x0 = [c["pct"] for c in datos["columnas"]]
    res = {"error": None, "factible": False, "pcts": x0, "pcts_antes": x0,
           "metas": [], "nutrientes": [], "mensajes": [],
           "factor_antes": None, "factor_despues": None}

    if n == 0:
        res["error"] = "La receta no tiene componentes."
        return res
    if not metas:
        res["error"] = "Define al menos una meta nutricional."
        return res
    for m in metas:
        if m.clave not in datos["coef"]:
            res["error"] = f"Nutriente desconocido: {m.clave}"
            return res
        if m.valor < 0:
            res["error"] = "Los valores objetivo no pueden ser negativos."
            return res

    lo, hi = [], []
    for i in range(n):
        if bloqueados[i]:
            lo.append(x0[i]); hi.append(x0[i])
        else:
            l = max(0.0, minimos[i]); h = min(100.0, maximos[i])
            if l > h:
                res["error"] = (f"El mínimo ({l:g}%) de «{datos['columnas'][i]['nombre']}» "
                                f"es mayor que su máximo ({h:g}%).")
                return res
            lo.append(l); hi.append(h)

    if sum(lo) > 100.0 + 1e-9:
        res["error"] = (f"Los componentes bloqueados y los % mínimos suman {sum(lo):.4f}% "
                        "(más de 100%): no hay forma de completar la receta. "
                        "Libera algún componente o baja un mínimo.")
        return res
    if sum(hi) < 100.0 - 1e-9:
        res["error"] = (f"Los componentes bloqueados y los % máximos suman solo {sum(hi):.4f}% "
                        "(menos de 100%): no se puede llegar a 100%. "
                        "Sube algún máximo o libera un componente.")
        return res

    H = humedad_final
    cand = _mejor_candidato(datos, metas, H, lo, hi, x0, con_dykstra=True)
    if cand is None:
        res["error"] = ("No existe ninguna combinación válida dentro de los límites "
                        "indicados (la merma resultante sería imposible). "
                        "Revisa los límites o la humedad final.")
        return res

    x = _redondear_receta(cand["x"], lo, hi)
    antes = calcular(datos, x0, H)
    desp = calcular(datos, x, H)
    res["pcts"] = x
    res["factor_antes"] = antes["factor"]
    res["factor_despues"] = desp["factor"]

    for clave, tot in desp["totales"].items():
        res["nutrientes"].append({
            "clave": clave, "etiqueta": datos["etiquetas"][clave],
            "antes": antes["totales"].get(clave), "despues": tot})

    todas = True
    for m in metas:
        sc = _escala(m, datos["coef"][m.clave])
        val = desp["totales"][m.clave]
        ok = _cumple(m, val, sc)
        todas = todas and ok
        mejor = None
        if not ok:
            c1 = _mejor_candidato(datos, [m], H, lo, hi, x0, con_dykstra=False)
            if c1 is not None:
                mejor = calcular(datos, c1["x"], H)["totales"][m.clave]
        res["metas"].append({
            "clave": m.clave, "etiqueta": datos["etiquetas"][m.clave].strip(),
            "condicion": m.condicion, "objetivo": m.valor,
            "antes": antes["totales"].get(m.clave), "despues": val,
            "cumple": ok, "mejor_posible": mejor})
    res["factible"] = todas

    # ── Mensajes ──
    if todas:
        if max(abs(a - b) for a, b in zip(x, x0)) < 5e-6:
            res["mensajes"].append("✅ La receta ya cumple todas las metas; no se necesitaron cambios.")
        else:
            res["mensajes"].append(
                "✅ Se encontró una fórmula que cumple todas las metas, con el menor "
                "cambio posible respecto a la receta original.")
    else:
        res["mensajes"].append(
            "⚠️ Las metas no se pueden cumplir con los límites y bloqueos actuales. "
            "Se muestra la aproximación más cercana posible.")
        solas_ok = True
        for r in res["metas"]:
            if r["cumple"]:
                continue
            txt = (f"• {r['etiqueta']} {_simbolo(r['condicion'])} {r['objetivo']:g}: "
                   f"con esta configuración el mejor valor alcanzable es "
                   f"{r['mejor_posible']:.4g}." if r["mejor_posible"] is not None
                   else f"• {r['etiqueta']} {_simbolo(r['condicion'])} {r['objetivo']:g}: "
                        "no se pudo evaluar.")
            res["mensajes"].append(txt)
            if r["mejor_posible"] is None or not _cumple(
                    Meta(r["clave"], r["condicion"], r["objetivo"]), r["mejor_posible"],
                    _escala(Meta(r["clave"], r["condicion"], r["objetivo"]),
                            datos["coef"][r["clave"]])):
                solas_ok = False
        if solas_ok:
            res["mensajes"].append(
                "Cada meta sería alcanzable por separado, pero no todas a la vez: "
                "se muestra el mejor compromiso.")
        else:
            res["mensajes"].append(
                "Sugerencia: libera componentes bloqueados, amplía sus rangos "
                "[mín, máx] o relaja el valor objetivo.")
    return res
