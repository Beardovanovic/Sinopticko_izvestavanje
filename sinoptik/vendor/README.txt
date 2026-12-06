Tuđi kod koji BRPIS nosi u sebi, neizmenjen (učitava ga samo sinoptik/spell.py, dodavanjem ovog foldera u sys.path).

spylls/   spylls 0.1.7 (Victor Shepelev, https://github.com/zverok/spylls), čist Python čitač Hunspell rečnika.
          Licenca: MPL-2.0 (spylls/LICENSE; isti tekst je u licence\MPL-2.0.txt prenosive verzije).
          Preuzeto iz spylls-0.1.7-py2.py3-none-any.whl sa PyPI-ja, bez primera rečnika (hunspell/data/en, ru, sv)
          i bez paketa "tests" iz wheel-a (taj paket bi u site-packages zaklonio naše testove; zato nije u
          requirements.txt).
