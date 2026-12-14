# NEXUS QUANTUM — Solana PAPER Copy Trader

## Modalità e limiti
- Solo rete Solana.
- PAPER only: capitale virtuale iniziale 100 USD; importo fisso per operazione 2 USD.
- Trading reale disabilitato nel codice (`REAL_TRADING_ENABLED = False`).
- Nessuna chiave privata o firma di transazioni necessaria.
- SQLite locale; GitHub Actions ripristina/salva la cache del database tra esecuzioni. La cache GitHub non è un archivio finanziario garantito: esportare backup periodici.

## Avvio su GitHub Actions
1. Caricare tutti i file del progetto nel repository, mantenendo `.github/workflows/main.yml`.
2. In **Settings → Secrets and variables → Actions** creare `BOT_TOKEN` e `ADMIN_USER_ID`.
3. Avviare **Actions → NEXUS QUANTUM → Run workflow**.
4. Il workflow resta attivo fino a circa 350 minuti e viene pianificato ogni 6 ore.

## Stato copy-trading
Il motore PAPER è collegato alla pipeline `copy_trader.py`. La pipeline accetta esclusivamente eventi marcati `VERIFIED_BUY` o `VERIFIED_SELL` con `swap_verified=True`. Gli eventi prodotti dal monitor attuale restano `UNCONFIRMED_SWAP`: non vengono convertiti in acquisti, perché un semplice aumento di token può essere un trasferimento o un airdrop.

La verifica dell'appartenenza dei wallet ai trader e la classificazione indipendente delle istruzioni DEX devono essere completate prima di abilitare l'esecuzione automatica. Anche RugCheck, da solo, non certifica il blocco della liquidità o l'assenza di wallet sospetti: in assenza di tali prove la pipeline rifiuta l'operazione. Questi blocchi sono intenzionali e non vanno rimossi per forzare operazioni.

## Importante
L'avvio riuscito del processo non significa che siano disponibili wallet verificati o segnali di swap verificati. Controllare i log e lo stato del bot Telegram. Questo progetto non garantisce profitti e non è pronto per trading reale.
