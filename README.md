# kaffeskab-batch

Batchsider for Haldrup Kaffesyndikat på https://k.kaffesyndikatet.dk.
QR-koden på hver pose peger på `/<batch>-<pose>`, fx `/84-012`. Siden viser ristningen ud fra `batches.json`.
`batches.json` bygges af `tools/gen_batches.py` fra Artisans ristelogs. Kun offentlige oplysninger.
