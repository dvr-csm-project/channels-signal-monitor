import sys, recording
from contextlib import contextmanager
import os, json, time, threading, sqlite3, re, hmac, ipaddress, logging
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.parse import urlsplit, quote

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
DATA=os.environ.get('DATA_DIR','/data')
DVR=os.environ.get('DVR_URL','http://192.168.0.10:8089').rstrip('/')
TUNER=os.environ.get('TUNER_URL','http://192.168.0.11').rstrip('/')
TOKEN=os.environ.get('ADMIN_TOKEN','')
DEFAULT={'dvr_ip':urlsplit(DVR).hostname,'tuner_ip':urlsplit(TUNER).hostname,'enabled':False,'recording_enabled':False,'recording_auto_trash':False,'recording_relaxed':False,'recording_threshold':60,'recording_lead':5,'threshold':60,'delay':3,'channels':{}}
LOCK=threading.RLock()
STATE={'tuners':[],'activity':{},'clients':[],'tuner_at':0,'dvr_at':0,'tuner_error':'','dvr_error':'','settings':dict(DEFAULT),'recording_upcoming':[],'recording_error':'','recording_at':0}
PENDING={}; COOLDOWN={}
FAILOVER_WORKERS=set()
ATTEMPTED=set()
SWITCH_TIMEOUT=15
RECOVERY_TIMEOUT=10
RECOVERY_WINDOW=60
Q=re.compile(r'(?<!\w)quality=(\d+)%')
CHANNEL=re.compile(r'^\d+(?:\.\d+)?$')
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
OPENER=build_opener(ProxyHandler({}),NoRedirect())
def get_json(url,method='GET',body=None,timeout=3):
    headers={'Accept':'application/json'}
    if body is not None: headers['Content-Type']='application/json'
    req=Request(url,method=method,headers=headers,data=json.dumps(body).encode() if body is not None else None)
    with OPENER.open(req,timeout=timeout) as r:
        raw=r.read(16_000_001 if url.endswith('/dvr/jobs') else 2_000_001)
        if not raw and method!='GET': return {}
        return json.loads(raw)
@contextmanager
def db():
    conn=sqlite3.connect(os.path.join(DATA,'monitor.sqlite3'),timeout=10)
    try:
        with conn: yield conn
    finally: conn.close()
def init():
    os.makedirs(DATA,exist_ok=True)
    with db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.execute('CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, value TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS events (ts REAL, device TEXT, channel TEXT, fallback TEXT, quality INTEGER, result TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS samples (ts REAL, tuner TEXT, channel TEXT, quality INTEGER, strength INTEGER, symbol INTEGER)')
        c.execute('CREATE INDEX IF NOT EXISTS samples_ts ON samples(ts)')
        row=c.execute('SELECT value FROM config WHERE id=1').fetchone()
        if row:
            saved=json.loads(row[0])
            if saved.get('recording_lead')==1:
                saved['recording_lead']=2
                logging.info('Migrated recording scheduling lead to 2 minutes')
            STATE['settings']=validate(saved)
        # Preserve saved switching state, but fail closed when no admin token is configured.
        if not TOKEN:
            STATE['settings'].update(enabled=False,recording_enabled=False,recording_auto_trash=False)
    recording.init(db)
    save_settings(STATE['settings'])
def save_settings(settings):
    with db() as c: c.execute('INSERT OR REPLACE INTO config VALUES (1,?)',(json.dumps(settings),))
def local_ip(value):
    try: a=ipaddress.IPv4Address(value)
    except (ValueError,TypeError): raise ValueError('Enter a valid IPv4 address')
    if not any(a in ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10')):
        raise ValueError('Use a private LAN or Tailscale IPv4 address')
    return str(a)
def dvr_url(settings): return 'http://'+settings['dvr_ip']+':'+str(urlsplit(DVR).port or 8089)
def tuner_url(settings): return 'http://'+settings['tuner_ip']+':'+str(urlsplit(TUNER).port or 80)
def validate(x):
    if not isinstance(x,dict): raise ValueError('Invalid settings')
    if type(x.get('enabled')) is not bool: raise ValueError('Invalid enabled flag')
    threshold=int(x['threshold']); delay=int(x['delay']); channels=x['channels']
    if not 0<=threshold<=100 or not 1<=delay<=30 or not isinstance(channels,dict) or len(channels)>30: raise ValueError('Invalid threshold, delay or mapping')
    if any(not isinstance(k,str) or not isinstance(v,str) or not CHANNEL.fullmatch(k) or not CHANNEL.fullmatch(v) or k==v for k,v in channels.items()): raise ValueError('Invalid channel mapping')
    if set(channels)&set(channels.values()): raise ValueError('A fallback cannot also be a monitored channel')
    re_enabled=x.get('recording_enabled',False); re_trash=x.get('recording_auto_trash',False)
    re_relaxed=x.get('recording_relaxed',False)
    if type(re_enabled) is not bool or type(re_trash) is not bool or type(re_relaxed) is not bool: raise ValueError('Invalid recording protection flags')
    re_threshold=int(x.get('recording_threshold',60)); re_lead=int(x.get('recording_lead',5))
    if not 0<=re_threshold<=100 or not 2<=re_lead<=60: raise ValueError('Invalid recording protection threshold or lead time')
    return {'recording_enabled':re_enabled,'recording_auto_trash':re_trash,'recording_relaxed':re_relaxed,'recording_threshold':re_threshold,'recording_lead':re_lead,'enabled':x['enabled'],'threshold':threshold,'delay':delay,'channels':channels,'dvr_ip':local_ip(x.get('dvr_ip',DEFAULT['dvr_ip'])),'tuner_ip':local_ip(x.get('tuner_ip',DEFAULT['tuner_ip']))}
def quality(line):
    m=Q.search(line)
    return int(m[1]) if m and 0<=int(m[1])<=100 else None
def streams(activity):
    for key,line in activity.items():
        if not isinstance(key,str) or not isinstance(line,str) or '-stream-' not in key: continue
        parts=key.rsplit('-',2)
        if len(parts)!=3: continue
        _,ch,ip=parts
        try:
            a=ipaddress.ip_address(ip)
            if a.version!=4 or not (a.is_private or a in ipaddress.ip_network('100.64.0.0/10')) or a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified: continue
        except ValueError: continue
        if not CHANNEL.fullmatch(ch) or not line.startswith('Watching ch'+ch+' '): continue
        yield key,ch,ip,quality(line),line

def eligible(clients,ip):
    return next((c for c in clients if isinstance(c,dict) and c.get('local_ip')==ip and str(c.get('platform','')).startswith(('tvOS','AndroidTV','FireTV'))),None)
def get_activity(settings):
    x=get_json(dvr_url(settings)+'/dvr')['activity']
    if not isinstance(x,dict): raise ValueError('Invalid activity response')
    return x

def event(device,ch,fb,q,result):
    with db() as c: c.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',(time.time(),device,ch,fb,q,result))
    logging.info('%s %s -> %s (%s%%): %s',device,ch,fb,q,result)


def verify_tuner_quality(settings, ch):
    """Conservatively verify direct OTA signal quality."""
    try:
        data = get_json(tuner_url(settings) + '/status.json')
        if not isinstance(data, list):
            return False, 'Invalid HDHomeRun response'

        matches = [
            t for t in data
            if isinstance(t, dict)
            and str(t.get('VctNumber', '')) == ch
            and t.get('TargetIP') == settings['dvr_ip']
        ]

        if not matches:
            return False, 'No matching active HDHomeRun tuner'

        readings = []
        for t in matches:
            q = t.get('SignalQualityPercent')
            if type(q) is not int or not 0 <= q <= 100:
                return False, 'Missing or invalid tuner quality'
            readings.append(q)

        if any(q > settings['threshold'] for q in readings):
            return False, 'Direct tuner quality: ' + str(readings)

        return True, 'Direct tuner quality: ' + str(readings)

    except Exception as e:
        return False, 'HDHomeRun verification unavailable: ' + str(e)

def settings_current(settings):
    with LOCK:
        return bool(TOKEN and settings['enabled']
                    and STATE['settings']==settings)


def playback_kind(status,ch,fb):
    if not isinstance(status,dict):
        return 'unknown'
    state=status.get('status')
    channel=status.get('channel') or {}
    if not isinstance(channel,dict):
        return 'unknown'
    number=str(channel.get('number') or '')

    if number==fb:
        return 'confirmed' if state=='playing' else 'fallback'
    if number and number!=ch:
        return 'other'
    if state=='stopped' and not status.get('now_playing'):
        return 'stopped'
    if state=='error' and not number and not status.get('now_playing'):
        return 'stopped'
    if number==ch and state in ('playing','buffering','error'):
        return 'original'
    return 'other'


def readback(base,ch,fb):
    for attempt in range(4):
        try:
            status=get_json(base+'/api/status')
            kind=playback_kind(status,ch,fb)
        except Exception:
            kind='unknown'
        if kind in ('confirmed','other'):
            return kind
        if attempt>=1 and kind in ('original','stopped'):
            return kind
        if attempt<3:
            time.sleep(1)
    return kind


def recovery_safe(settings,key,ch,ip,fb,allow_healthy=False):
    if not settings_current(settings):
        return False
    activity=get_activity(settings)
    for k,other,client,q,line in streams(activity):
        if client!=ip:
            continue
        if other!=ch:
            return False
        if k!=key:
            return False
        if not allow_healthy and q is not None and q>settings['threshold']:
            return False
    return True


def failover_worker(key,ch,ip,q,settings):
    base=f'http://{ip}:57000'
    fb=settings['channels'][ch]
    device=ip

    try:
        clients=get_json(dvr_url(settings)+'/dvr/clients/info')
        c=eligible(clients,ip)
        if not c:
            return
        device=c.get('hostname',ip)

        status=get_json(base+'/api/status')
        if playback_kind(status,ch,fb)!='original':
            return

        fresh=get_activity(settings)
        line=fresh.get(key,'')
        q2=quality(line)
        if not line.startswith('Watching ch'+ch+' '):
            return
        if q2 is None or q2>settings['threshold']:
            return
        q=q2

        verified,reason=verify_tuner_quality(settings,ch)
        if not verified:
            event(device,ch,fb,q,'Failover suppressed: '+reason)
            return

        with LOCK:
            if not settings_current(settings):
                return
            ATTEMPTED.add(key)

        logging.info('Failover verified: %s %s',ch,reason)
        deadline=time.monotonic()+RECOVERY_WINDOW

        def may_send():
            if not settings_current(settings):
                return False
            if time.monotonic()>=deadline:
                event(device,ch,fb,q,'Recovery cancelled: time limit reached')
                return False
            return True

        status=get_json(base+'/api/status')
        if playback_kind(status,ch,fb) not in ('original','stopped'):
            return

        if not may_send():
            return

        try:
            get_json(base+'/api/play/channel/'+quote(fb,safe=''),
                     'POST',timeout=SWITCH_TIMEOUT)
        except Exception as e:
            logging.warning('Initial switch request for %s: %s',device,e)

        kind=readback(base,ch,fb)

        if kind=='confirmed':
            event(device,ch,fb,q,'Switch confirmed: independent verification')
            return

        if kind not in ('original','stopped'):
            event(device,ch,fb,q,
                  'Switch not confirmed: recovery skipped ('+kind+')')
            return

        if not recovery_safe(settings,key,ch,ip,fb,
                             allow_healthy=(kind=='stopped')):
            event(device,ch,fb,q,'Recovery cancelled: playback or settings changed')
            return

        # Recheck immediately before resetting the failed session.
        status=get_json(base+'/api/status')
        kind=playback_kind(status,ch,fb)

        if kind=='confirmed':
            event(device,ch,fb,q,'Switch confirmed: delayed response')
            return

        if kind not in ('original','stopped'):
            return

        if not may_send():
            return

        logging.info('Attempting playback recovery for %s',device)

        try:
            get_json(base+'/api/stop','POST',timeout=RECOVERY_TIMEOUT)
        except Exception as e:
            logging.warning('Recovery stop for %s: %s',device,e)

        status=get_json(base+'/api/status')
        kind=playback_kind(status,ch,fb)

        if kind=='confirmed':
            event(device,ch,fb,q,'Switch confirmed during recovery')
            return

        if kind not in ('original','stopped'):
            event(device,ch,fb,q,'Recovery cancelled: playback changed')
            return

        if not recovery_safe(settings,key,ch,ip,fb,
                             allow_healthy=(kind=='stopped')):
            event(device,ch,fb,q,'Recovery cancelled: playback or settings changed')
            return

        # Check again after refreshing DVR activity.
        previous_kind=kind
        status=get_json(base+'/api/status')
        kind=playback_kind(status,ch,fb)

        if kind=='confirmed':
            event(device,ch,fb,q,'Switch confirmed during recovery')
            return

        if kind not in ('original','stopped'):
            event(device,ch,fb,q,'Recovery cancelled: playback changed')
            return

        if previous_kind=='stopped' and kind!='stopped':
            event(device,ch,fb,q,'Recovery cancelled: playback restarted')
            return

        if not may_send():
            return

        try:
            get_json(base+'/api/play/channel/'+quote(fb,safe=''),
                     'POST',timeout=SWITCH_TIMEOUT)
        except Exception as e:
            logging.warning('Recovery tune for %s: %s',device,e)

        kind=readback(base,ch,fb)

        if kind=='confirmed':
            event(device,ch,fb,q,'Switch confirmed after playback recovery')
        else:
            event(device,ch,fb,q,
                  'Switch not confirmed after recovery ('+kind+')')

    except Exception as e:
        event(device,ch,fb,q,'Failover interrupted: '+str(e)[:120])

    finally:
        with LOCK:
            FAILOVER_WORKERS.discard(ip)
            COOLDOWN[ip]=time.monotonic()+30


def process(activity,settings,now):
    with LOCK:
        if not settings_current(settings):
            PENDING.clear()
            return

        active={key:(ch,ip,q)
                for key,ch,ip,q,line in streams(activity)
                if ch in settings['channels']
                and q is not None
                and q<=settings['threshold']}

        ATTEMPTED.intersection_update(active)

        for key in list(PENDING):
            if key not in active:
                PENDING.pop(key,None)

        for key,(ch,ip,q) in active.items():
            if key in ATTEMPTED:
                PENDING.pop(key,None)
                continue

            if ip in FAILOVER_WORKERS:
                PENDING.pop(key,None)
                continue

            pending_since=PENDING.setdefault(key,now)

            if now-pending_since<settings['delay']:
                continue

            if now<COOLDOWN.get(ip,0):
                continue

            if len(FAILOVER_WORKERS)>=8:
                continue

            PENDING.pop(key,None)
            FAILOVER_WORKERS.add(ip)

            try:
                threading.Thread(
                    target=failover_worker,
                    args=(key,ch,ip,q,settings),
                    daemon=True
                ).start()
            except Exception:
                FAILOVER_WORKERS.discard(ip)
                raise


def dvr_loop():
    next_clients=0; previous_settings=None
    while True:
        start=time.monotonic()
        with LOCK: settings=json.loads(json.dumps(STATE['settings']))
        if settings!=previous_settings:
            with LOCK:
                PENDING.clear()
                COOLDOWN.clear()
                ATTEMPTED.clear()
            next_clients=0; previous_settings=settings
        try:
            activity=get_activity(settings)
            with LOCK:
                if STATE['settings']!=settings: continue
                STATE.update(activity=activity,dvr_at=time.time(),dvr_error='')
            if start>=next_clients:
                try:
                    clients=get_json(dvr_url(settings)+'/dvr/clients/info')
                    with LOCK:
                        if STATE['settings']!=settings: continue
                        STATE['clients']=[{'hostname':c.get('hostname'),'local_ip':c.get('local_ip'),'platform':c.get('platform'),'connected':c.get('connected')} for c in clients if isinstance(c,dict)]
                except Exception as e: logging.warning('Client discovery: %s',e)
                next_clients=start+30
            process(activity,settings,time.monotonic())
        except Exception as e:
            PENDING.clear()
            with LOCK:
                if STATE['settings']==settings: STATE['dvr_error']=str(e)
        # Additional confirmation poll when any candidate is pending.
        wait=5
        if PENDING:
            wait=min(wait,max(0.2,min(PENDING.values())+settings['delay']-time.monotonic()))
        time.sleep(max(0.2,wait-(time.monotonic()-start) if wait==5 else wait))

# Local RF multiplex labels for diagnostics only. Never used for failover.
RF_LABELS={}  # Optional site-specific RF labels.

def describe_tuner(t):
    if not isinstance(t,dict): raise ValueError('Invalid tuner entry')
    t=dict(t)
    if t.get('VctNumber'):
        t.update(MonitorChannel=str(t['VctNumber']),MonitorName=t.get('VctName',''),MonitorMode='virtual')
    else:
        f=t.get('Frequency')
        if type(f) is int and f>0:
            ch,name=RF_LABELS.get(f,(f'RF {f/1000000:g} MHz',''))
            t.update(MonitorChannel=ch,MonitorName=name,MonitorMode='rf')
        else:
            t.update(MonitorChannel=None,MonitorName='',MonitorMode='idle')
    return t

def tuner_samples(data,ts):
    return [(ts,t.get('Resource'),t['MonitorChannel'],t.get('SignalQualityPercent'),t.get('SignalStrengthPercent'),t.get('SymbolQualityPercent')) for t in data if t.get('MonitorChannel') and type(t.get('SignalQualityPercent')) is int and 0<=t['SignalQualityPercent']<=100]

def tuner_loop():
    sample_at=0; purge_at=0; previous_ip=None
    while True:
        start=time.monotonic(); ts=time.time()
        with LOCK: settings=dict(STATE['settings'])
        if settings['tuner_ip']!=previous_ip: sample_at=0; previous_ip=settings['tuner_ip']
        try:
            data=get_json(tuner_url(settings)+'/status.json')
            if not isinstance(data,list): raise ValueError('Invalid tuner response')
            data=[describe_tuner(t) for t in data]
            with LOCK:
                if STATE['settings']['tuner_ip']!=settings['tuner_ip']: continue
                STATE.update(tuners=data,tuner_at=ts,tuner_error='')
            if start>=sample_at:
                with db() as c:
                    c.executemany('INSERT INTO samples VALUES (?,?,?,?,?,?)',tuner_samples(data,ts))
                sample_at=start+10
            if start>=purge_at:
                with db() as c:
                    c.execute('DELETE FROM samples WHERE ts<?',(ts-7*86400,)); c.execute('DELETE FROM events WHERE ts<?',(ts-90*86400,))
                purge_at=start+3600
        except Exception as e:
            with LOCK:
                if STATE['settings']['tuner_ip']==settings['tuner_ip']: STATE['tuner_error']=str(e)
        time.sleep(max(.1,1-(time.monotonic()-start)))

def recording_loop():
    monitor=recording.Monitor(sys.modules[__name__])
    while True:
        start=time.monotonic()
        with LOCK: settings=json.loads(json.dumps(STATE['settings']))
        try:
            upcoming=monitor.tick(settings)
            with LOCK:
                if STATE['settings']==settings: STATE.update(recording_upcoming=upcoming,recording_at=time.time(),recording_error='')
        except Exception as e:
            with LOCK:
                if STATE['settings']==settings: STATE['recording_error']=str(e)
        time.sleep(max(.2,30-(time.monotonic()-start)))

class Handler(BaseHTTPRequestHandler):
    def reply(self,x,code=200,typ='application/json'):
        b=json.dumps(x).encode() if typ=='application/json' else x
        self.send_response(code); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/':
            with open(os.path.join(os.path.dirname(__file__),'index.html'),'rb') as f: self.reply(f.read(),typ='text/html; charset=utf-8')
        elif path=='/health': self.reply({'ok':True})
        elif path=='/api/status':
            with LOCK: snapshot=json.loads(json.dumps(STATE))
            with db() as c:
                snapshot['events']=[dict(zip(('ts','device','channel','fallback','quality','result'),r)) for r in c.execute('SELECT * FROM events ORDER BY ts DESC LIMIT 50')]
                snapshot['history']=[list(r) for r in c.execute('SELECT ts,channel,quality,tuner FROM samples WHERE ts>? ORDER BY ts',(time.time()-3600,))]
            snapshot['recordings']=recording.load(db)[:200]
            snapshot['admin_configured']=bool(TOKEN); self.reply(snapshot)
        else: self.reply({'error':'Not found'},404)
    def do_POST(self):
        if self.path!='/api/settings': return self.reply({'error':'Not found'},404)
        if not TOKEN or not hmac.compare_digest(self.headers.get('X-Admin-Token',''),TOKEN): return self.reply({'error':'Invalid admin token'},403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=16384: raise ValueError('Invalid request size')
            payload=json.loads(self.rfile.read(n))
            if not isinstance(payload,dict): raise ValueError('Invalid settings')
            with LOCK:
                old=STATE['settings']
                settings=validate({**old,**payload})
                save_settings(settings); STATE['settings']=settings
                if old['dvr_ip']!=settings['dvr_ip']: STATE.update(activity={},clients=[],dvr_at=0,dvr_error='',recording_upcoming=[],recording_at=0,recording_error='')
                if old['tuner_ip']!=settings['tuner_ip']: STATE.update(tuners=[],tuner_at=0,tuner_error='')
            self.reply({'ok':True})
        except Exception as e: self.reply({'error':str(e)},400)
    def log_message(self,*args): pass

if __name__=='__main__':
    init()
    threading.Thread(target=tuner_loop,daemon=True).start()
    threading.Thread(target=dvr_loop,daemon=True).start()
    threading.Thread(target=recording_loop,daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0',5055),Handler).serve_forever()
