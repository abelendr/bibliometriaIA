# Reproducción

## Reproducción exacta y sin conexión

1. Instale Python 3.8 y las versiones de `requirements.txt`.
2. Ejecute `python code/verify.py` para comprobar integridad y denominadores.
3. Ejecute `python code/reproduce.py` para recalcular tablas, figuras y métricas.
4. Compare `reproduced/` con los valores congelados de `results/`.

La reproducción usa etiquetas temáticas congeladas. Las reglas completas están
en `results/tables/thematic_codebook_*.csv` y la evidencia de validación en
`data/validation/`. Los abstracts se excluyen por minimización y condiciones de
redistribución; por tanto, el repositorio reproduce las métricas posteriores a
la clasificación, no redistribuye el texto usado para volver a clasificar cada
registro desde cero.

## Recuperación futura

`python code/run_pipeline.py search-scopus` y `search-openalex` ejecutan las
consultas de `config/config.json`. Use variables de entorno para credenciales;
nunca las escriba en el repositorio. Los resultados futuros pueden variar por
cambios de indexación, citas o metadatos.
