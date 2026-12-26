# Add-on CANVAS per COSMOS

Due plugin Kalico e una macro di pulizia facoltativa per la **Elegoo Centauri Carbon con l'unità multicolore CANVAS** con **COSMOS (OpenCentauri)** e AFC.

Provati su COSMOS 26.11.0 (Kalico + AFC), CC1 + CANVAS, PLA e PETG, stampe multicolore fino a 27 cambi colore e stampe monocolore di oltre 4 ore.

*English version: [README.md](README.md)*

## 1. tangle_assist: spinta invece della pausa

Comportamento originale: lo switch tangle nella testina mette in pausa la stampa appena scatta. Durante la stampa i motori delle lane del CANVAS sono spenti, quindi l'estrusore deve tirare il filamento attraverso il riduttore della lane. La tensione fa scattare spesso lo switch: pause false e sottoestrusione.

Con il plugin, quando lo switch scatta:

1. il motore della lane attiva spinge il filamento in avanti (predefinito 50 mm/s);
2. appena lo switch si libera, il motore si ferma e la stampa continua;
3. solo se dopo `max_time` (predefinito 1,8 s) lo switch è ancora premuto, il motore si ferma e la stampa va in pausa.

Sicurezze:

- lo stop è gestito da un timer del reactor, quindi non dipende dalla coda G-code;
- AFC ha sempre la precedenza: se durante una spinta AFC deve usare un motore (cambio colore, scarico), la spinta viene fermata prima, così il driver non risponde mai "already running";
- **watchdog di stallo**: ogni 0,5 s controlla i 4 motori. Con AFC fermo, un motore che resta acceso per 3 s al 90% di potenza o più con il sensore hall fermo, oppure in retromarcia, viene spento e compare un messaggio in console. Il driver drv8833 non ha un rilevamento di stallo proprio. Il watchdog non interviene durante i caricamenti e gli scarichi di AFC, quando il motore della lane spinge di proposito contro l'estrusore;
- se lo switch resta premuto senza spinta in corso (ad esempio un avvio perso), la spinta viene rilanciata;
- il plugin non interviene durante i cambi colore, il riscaldamento o fuori stampa.

Il plugin scrive una riga in console per ogni intervento, ad esempio `Tensione su CANVAS_4: assist 50 mm/s (intervento 12)`. I messaggi sono in italiano.

Comandi:

| Comando | Effetto |
|---|---|
| `TANGLE_ASSIST_START LANE=CANVAS_n [SPEED=] [TIME=]` | spinge una lane (usato dalla macro dello switch) |
| `TANGLE_ASSIST_STOP` | ferma la spinta |
| `TANGLE_ASSIST_ENABLE ENABLE=0/1` | disattiva / attiva l'assist |

Stato (`printer.tangle_assist`): `enabled`, `events`, `last_result`, `hooked` (deve essere 4), `stall_stops`, `last_stall`, `stale_stops`, `retriggers`.

## 2. afc_automap: abbinamento per colore e materiale

A ogni avvio stampa, prima di `PRINT_START`, il plugin legge l'intestazione dello slicer nel file G-code (`filament_colour`, `filament_type`, `filament used [mm]`). Per ogni filamento usato dalla stampa sceglie la lane del CANVAS caricata con lo stesso materiale e il colore più vicino, ed esegue `SET_MAP` in AFC.

Così non si stampa con la bobina sbagliata quando l'ordine dei filamenti nello slicer non corrisponde all'abbinamento delle lane in AFC. Se un filamento non ha una lane corrispondente, la stampa viene fermata **prima del riscaldamento** con un messaggio di errore.

- Il confronto del materiale è permissivo: un nome deve contenere l'altro (`PETG` corrisponde a `PETG-GF`).
- `max_color_distance` (predefinito 80, distanza RGB) stabilisce quanto può essere diverso un colore.
- Comandi: `AFC_AUTOMAP` (esegue subito l'abbinamento), `AFC_AUTOMAP_ENABLE ENABLE=0/1`.

## 3. canvas_clean_nozzle.cfg: pulizia dell'ugello più accurata (facoltativa)

La `CLEAN_NOZZLE` originale fa una passata sulla lama a V e tre sulla spazzola. Questa macro la sostituisce, nella stessa posizione, con due fasi:

1. a caldo, senza ventola: 3 raschiature sulla lama a V e 6 passate sulla spazzola. Nella prima pulizia di `PRINT_START` (temperatura originale 200 °C) la fase a caldo si fa a 230 °C, perché a 200 °C il residuo di PETG è ancora gommoso e viene spalmato invece che tolto;
2. ventola al massimo per 2 s mentre l'ugello torna alla temperatura di destinazione, poi altre 3 raschiature e 6 passate.

Parametri: `SCRAPES`, `PASSES`, `HOT_TEMP`, `Y_WIGGLE` (zig-zag verso il davanti, spento di base), più `TARGET` e `RETRACT` come l'originale.

Installazione: carica `canvas_clean_nozzle.cfg` e aggiungi `[include canvas_clean_nozzle.cfg]` in fondo a `printer.cfg`, dopo gli altri include, poi `FIRMWARE_RESTART`. Non serve nessun plugin.

### Supporto per il tampone in silicone della Bambu Lab P2S

`Porta_pad_p2s.step` è un supporto che permette di montare il tampone di pulizia in silicone della Bambu Lab P2S al posto di quello originale della CC1 versione CANVAS (file STEP, da stampare). La macro di pulizia qui sopra funziona con questo supporto nella posizione originale.

## Installazione

Klipper non parte se le sezioni di configurazione ci sono prima che i plugin siano nella cartella plugins, quindi l'installazione ha due fasi.

1. Carica `tangle_assist.py`, `afc_automap.py` e `canvas_tangle_assist.cfg` nella cartella config (`/etc/klipper/config`) da Mainsail o Fluidd.
2. Commenta temporaneamente le sezioni `[tangle_assist]` e `[afc_automap]` in `canvas_tangle_assist.cfg`.
3. Aggiungi in fondo a `printer.cfg`, prima del blocco `#*#` di SAVE_CONFIG:
   ```
   [include canvas_tangle_assist.cfg]
   ```
4. Esegui `FIRMWARE_RESTART`, poi `RUN_SHELL_COMMAND CMD=INSTALL_TANGLE_ASSIST` (copia i plugin in `/etc/klipper/plugins`).
5. Togli il commento alle due sezioni e **riavvia il servizio Klipper** (un `FIRMWARE_RESTART` non ricarica il codice dei plugin).
6. Controlla in console: `printer.tangle_assist.hooked` deve essere 4 e `printer.afc_automap.hooked` true.

Dopo un aggiornamento di COSMOS la cartella plugins di solito resta. Dopo un ripristino completo di COSMOS, ripeti l'installazione. Tieni un backup della cartella config.

Per rimuovere: cancella la riga include da `printer.cfg` e riavvia Klipper.

## Configurazione

```ini
[tangle_assist]
speed: 50              # mm/s velocità di spinta
max_time: 1.8          # s massimi di spinta per evento, poi pausa
disengage_distance: 0  # mm breve retrazione dopo la spinta (0 = spenta, consigliato)
disengage_speed: 30
stall_time: 3          # s prima di spegnere un motore in stallo
stall_duty: 90         # % di potenza considerata stallo

[afc_automap]
enabled: True
max_color_distance: 80
```

`disengage_distance` è 0 perché la retrazione di 0,5 mm a volte lasciava il motore bloccato in retromarcia: il movimento del drv8833 si ferma solo dopo un impulso hall (circa 3 mm), quindi un movimento corto che si blocca non finisce mai.

## Errori di tastatura ("Probe triggered prior to movement")

La CC1 tasta con 4 celle di carico sotto il piano. Se la mappatura del piano fallisce in punti casuali con `Probe triggered prior to movement`, `TAP_CHRONOLOGY` o `TAP_BREAK_CONTACT_TOO_LATE`:

1. Pulisci l'ugello: basta una piccola goccia di PETG per rovinare i tocchi.
2. Controlla le celle a stampante ferma: `LOAD_CELL_TARE`, poi `LOAD_CELL_READ` qualche volta. A piano libero tutti e 4 i canali devono restare entro pochi grammi. Poi premi un angolo e rilascia: tutti i canali devono tornare vicino a zero.
3. Un canale che salta di decine di grammi a riposo, o che resta spostato dopo una pressione, indica un problema meccanico: qualcosa che tocca o blocca il piano (cavi, bordo del piano contro il telaio, spazzola, residui sotto il piano). Sulla mia macchina la causa era la custodia decorativa in plastica sotto la lastra di alluminio del piano: la lastra ci entra a misura ed è avvitata alla custodia, quindi quando il piano scalda la lastra non può dilatarsi liberamente e tutto il gruppo si vincola. Prima di toglierla un canale restava a −1 kg dopo una pressione; dopo averla tolta tutti i canali tornavano entro pochi grammi. Per toglierla senza dissaldare i fili del piano riscaldato ho dovuto romperla: fallo solo se te la senti, e tieni i cavi del piano lontani dal telaio.
4. Anche un'attesa più lunga aiuta le celle ad assestarsi: imposta `heatsoak = 4` (minuti) in `cosmos.conf` e riavvia tutta la macchina.

## Consiglio hardware

Una molla più morbida nell'hub 4-in-1 ha fatto una netta differenza: quella originale è molto più dura di quella Bambu.

## Limiti

- Provato su una sola macchina (CC1 + una unità CANVAS).
- Il TPU 95A attraverso il CANVAS non funziona bene: l'odometro della lane slitta e l'assist non può rimediare.

## Licenza

GNU GPLv3, come Klipper e Kalico.
