"""Read-only HDHomeRun RF and virtual-channel diagnostics."""
import json
import os
import time
import urllib.request
from datetime import datetime

URL = os.environ.get('TUNER_URL', 'http://192.168.0.11').rstrip('/') + '/status.json'
RF_LABELS = {}  # Optional site-specific frequency: channel mapping.

def lines(tuners, stamp):
    for t in tuners:
        f = t.get('Frequency')
        ch = t.get('VctNumber')
        mode = 'virtual'
        if not ch:
            if type(f) is not int or f <= 0:
                continue
            ch = RF_LABELS.get(f, f'RF-{f}Hz')
            mode = 'rf'
        yield (f"{stamp} {t.get('Resource')} {ch} "
               f"SS={t.get('SignalStrengthPercent')} "
               f"SNQ={t.get('SignalQualityPercent')} "
               f"SEQ={t.get('SymbolQualityPercent')} MODE={mode} FREQ={f}")

def main():
    while True:
        start = time.monotonic()
        try:
            with urllib.request.urlopen(URL, timeout=2) as r:
                tuners = json.load(r)
            stamp = datetime.now().isoformat(sep=' ', timespec='milliseconds')
            for line in lines(tuners, stamp):
                print(line, flush=True)
        except Exception as e:
            print(datetime.now(), 'ERROR', e, flush=True)
        time.sleep(max(0.1, 1 - (time.monotonic() - start)))

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
