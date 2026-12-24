# Presentatie van de demo

Deze map bevat de presentatie van de demo als reveal.js-slides.
De indeling volgt `docs/demo/draaiboek.md`, en `tests/demo/test_presentatie.py` controleert die koppeling.
Open `index.html` in Chrome of Firefox.
De presentatie werkt zonder internet, zonder server en zonder bouwstap.
De opname hoort als `demo-keten.webm` naast `index.html` te staan.
`just demo-presentation` zet de presentatie en de opname samen in één zip.

## Licenties

De code van deze repository valt onder de MPL-2.0.
Drie onderdelen in deze map vallen daar niet onder.

- Het merk van Cefero in `brand/` is eigendom van Cefero en valt niet onder de MPL-2.0.
- reveal.js in `vendor/reveal/` valt onder de MIT-licentie, met de tekst in `vendor/reveal/LICENSE`.
- De lettertypen Geist en Fraunces in `fonts/` vallen onder de SIL Open Font License, met de teksten in `fonts/OFL-geist.txt` en `fonts/OFL-fraunces.txt`.

## Overgenomen bestanden

De bestanden onder `vendor/`, `fonts/` en `brand/` zijn kopieën van de bron.
reveal.js komt uit het npm-pakket `reveal.js@6.0.2`, met de `integrity` die de npm-registry noemt.
De lettertypen en het merk komen uit de interne merkmap van Cefero.
De twee geanimeerde SVG's missen één blok ten opzichte van de bron.
Dat blok is `@media (prefers-color-scheme: dark){...}`, dat de inkt licht maakt in donkere modus.
Zo blijft de inkt donker op de lichte slides.
De andere bestanden zijn byte voor byte gelijk aan de bron.
`.pre-commit-config.yaml` sluit deze mappen uit van de hooks die witruimte en regeleinden aanpassen.

| Bestand | sha256 |
|---|---|
| `vendor/reveal/reveal.js` | `aa1bbbf2617b23a623b23612cb3c5bdb63de512e652bf20fcfa832b045d37844` |
| `vendor/reveal/reveal.css` | `615ee850cbbb98a0f688b60ed37b21819a3f54c9f3e6f20e33e63693ab74a0c0` |
| `vendor/reveal/LICENSE` | `b2883e4b610bfa1b4d8fff84c4d4b825cc7d553cbd9fec4777c04068a2859dc0` |
| `fonts/geist-latin-wght-normal.woff2` | `19f9c92546aa300c312235e3125af1b81394d8db9a4bc4a425cd5b641d2d54e1` |
| `fonts/fraunces-latin-400-italic.woff2` | `ed2efc3595c8a2a1dbf3bab1a287cf3522c42d59e535356a7d4ab5c374a8ff41` |
| `fonts/OFL-geist.txt` | `71609cbb5c78b5870d712eab73a31d76622635c6ed034ab5cee3b9ecbda8685f` |
| `fonts/OFL-fraunces.txt` | `cd3384cafac6f2bddc3955273958a2e029f97027c8037ac539ef5744a77b579e` |
| `brand/cefero-lockup-light.svg` | `083cdbd8441b4a92e5c9aa49f55d3e4e8f4c5bd4ba3ef5e05fecb8f5be7ee7ab` |
| `brand/cefero-verbinden.svg` | `23ccac83cc390dbd852a116d86abcfbf38d2be53b88eef190d9fd63b3077f544` |
| `brand/cefero-datastroom.svg` | `f4364c0b48e22da11bf49334079b72e593fd853d8cb63a5155df4b5403b151e7` |
