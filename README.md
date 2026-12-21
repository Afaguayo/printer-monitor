# Printer Monitor

A lightweight desktop dashboard that watches network printers in real time.

![status cards for three printers](docs/screenshot.png)

For each printer it shows:

- **Status**: idle, printing, warming up, or unreachable, with a coloured strip (green OK, amber warning, red error, grey offline)
- **Problems** reported by the printer: low or no paper, paper jam, door open, low or no toner, service requested, and more
- **Ink, toner and drum levels** as live bars, with supplies under 10 % flagged
- **Front-panel text**, model, uptime and response time
- A clickable IP that opens the printer's built-in web page

## Requirements

- Python 3.9+ with Tkinter (included in the standard Windows installer)
- No third-party packages: SNMP is implemented in `snmp.py` with the standard library
- SNMP v2c enabled on the printers (community `public` is the usual default). Printers without SNMP still show as online or offline through a port 9100 check.

## Run

```bat
run.bat
```

or `python app.py`. `run.bat` uses `pythonw`, so no console window stays open.

## Configure

Edit `printers.json`:

```json
{
  "interval_seconds": 10,
  "community": "public",
  "low_supply_pct": 10,
  "printers": [
    { "name": "Brother", "ip": "192.168.1.74" }
  ]
}
```

## Resource use

One background thread polls every printer in parallel (a handful of small UDP packets per printer per cycle). Static data such as the model and supply names is cached after the first poll, and the window redraws only when something changes. Measured on Windows 11 with three printers: about 1 % of one CPU core and 20 MB of RAM.

## Files

| File | Purpose |
|---|---|
| `app.py` | Tkinter GUI |
| `poller.py` | Reads the Host Resources and Printer MIBs, then works out the state |
| `snmp.py` | Minimal SNMP v2c GET/GETNEXT client |
| `test_snmp.py` | Codec tests: `python -m unittest test_snmp` |
