# Inteligencia artificial en auditoría forense

Repositorio reproducible del estudio bibliométrico sobre inteligencia artificial
aplicada a auditoría forense, contabilidad forense y fraude financiero.

El corpus principal contiene **504 registros Scopus** recuperados y cribados con
fecha de corte del **22 de julio de 2026**. OpenAlex se usa únicamente para
completar metadatos y auditar sensibilidad al sesgo de fuente; sus registros no
se incorporan a los análisis sustantivos del manuscrito.

## Inicio rápido

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python code/verify.py
python code/reproduce.py
```

`reproduce.py` escribe una reconstrucción independiente en `reproduced/`. Los
resultados publicados y congelados permanecen en `results/`.

## Estructura

- `code/`: recuperación opcional desde APIs, reglas, análisis y verificación.
- `config/`: búsquedas finales, ventana temporal y parámetros congelados.
- `data/`: datos analíticos mínimos y validaciones, sin abstracts completos.
- `results/`: métricas, tablas y ocho figuras citadas en el artículo o suplemento.
- `docs/`: diccionario, procedencia, validación y límites de reutilización.
- `supplement/`: información suplementaria final en PDF.

La recuperación en vivo requiere `SCOPUS_API_KEY` y, cuando corresponda,
`OPENALEX_API_KEY`. Las bases cambian con el tiempo; por ello, una nueva descarga
no necesariamente reproduce la instantánea histórica. Consulte
`docs/REPRODUCIBILITY.md` y `docs/DATA_AVAILABILITY.md`.

## English

This repository contains the minimal frozen analytical data, code, validation
evidence, and published outputs required to reproduce the study. Run
`python code/verify.py` and `python code/reproduce.py`. Full provider exports,
API responses, caches, and abstracts are intentionally excluded.

## Licencias

El código se distribuye bajo MIT. Los datos derivados, figuras y documentación
se distribuyen bajo CC BY 4.0. Los metadatos de terceros conservan las
condiciones de sus proveedores.
