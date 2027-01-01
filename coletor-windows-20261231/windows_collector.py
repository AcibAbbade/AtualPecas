"""Configuração do coletor Windows. O painel seleciona uma fila instalada, nunca uma porta de rede livre."""
import json
import re
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID
from fastapi import HTTPException
from pydantic import BaseModel, Field

INVENTORY = 'wa4_windows_inventory_v1'
SELECTION = 'wa4_windows_selection_v1'
SIMULATIONS = 'wa4_training_since_v1'
COLLECTORS = 'wa4_windows_collectors_v1'
ONLINE_SECONDS = 45
STATION_RETENTION_SECONDS = 7 * 24 * 3600


class Device(BaseModel):
    name: str = Field(min_length=1, max_length=220)
    port: str = Field(min_length=1, max_length=240)
    default: bool
    offline: bool
    kind: Literal["spooler", "serial", "network"] = "spooler"
    hardware_id: str = Field(default="", max_length=260)


class TestPrintResult(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    station: UUID
    ok: bool = False
    detail: str = Field(default="", max_length=600)


class Inventory(BaseModel):
    station: UUID
    printers: list[Device] = Field(max_length=80)
    label: str = Field(default="", max_length=120)
    agent_version: str = Field(default="", max_length=40)
    diagnostics: str = Field(default="", max_length=1000)
    environment: str = Field(default="", max_length=8000)
    test_print_result: TestPrintResult | None = None


class Selection(BaseModel):
    station: UUID
    mode: Literal["default","manual","paused"]
    name: str = Field(max_length=220)
    port: str = Field(max_length=240)
    width: Literal[32,42,48]
    kind: Literal["spooler", "serial", "network"] = "spooler"


class TrainingSender(BaseModel):
    sender: str = Field(max_length=15, pattern=r"^[1-9][0-9]{9,14}$")


def read(cur, key):
    row = cur.execute("SELECT valor FROM app_settings WHERE chave=%s", (key,)).fetchone()
    return json.loads(row['valor'] if isinstance(row,dict) else row[0]) if row else {}


def save(cur, key, value):
    cur.execute("""INSERT INTO app_settings(chave,valor,descricao) VALUES (%s,%s,'Configuração do coletor WhatsApp 4')
        ON CONFLICT (chave) DO UPDATE SET valor=EXCLUDED.valor""", (key,json.dumps(value)))


def recent(report, now=None):
    if not isinstance(report, dict):
        return False
    current = datetime.now(timezone.utc).timestamp() if now is None else now
    try:
        seen = float(report.get('seen') or 0)
    except (TypeError, ValueError):
        return False
    return 0 <= current - seen <= ONLINE_SECONDS


def collectors(cur, now=None):
    """Inventário por computador (estação), mantendo compatibilidade com o registro antigo."""
    data = read(cur, COLLECTORS)
    stations = {}
    if isinstance(data, dict) and isinstance(data.get('stations'), dict):
        for report in data['stations'].values():
            if isinstance(report, dict) and report.get('station'):
                stations[str(report['station'])] = report
    legacy = read(cur, INVENTORY)
    if isinstance(legacy, dict) and legacy.get('station') and str(legacy['station']) not in stations:
        stations[str(legacy['station'])] = legacy
    current = datetime.now(timezone.utc).timestamp() if now is None else now
    return {
        key: report for key, report in stations.items()
        if isinstance(report, dict) and current - float(report.get('seen') or 0) <= STATION_RETENTION_SECONDS
    }


def report_for(stations, station):
    if not isinstance(stations, dict):
        return None
    return stations.get(str(station))


def validate(selection, stations, now=None):
    if selection['mode']=='paused':
        return
    report = report_for(stations, selection['station'])
    if not report or not recent(report, now) or str(report.get('station')) != str(selection['station']):
        raise HTTPException(409,'Atualize a lista no computador coletor conectado.')
    matches = [p for p in report.get('printers',[])
               if (p.get('name'),p.get('port')) == (selection['name'],selection['port'])]
    if len(matches)!=1 or matches[0].get('offline') or (selection['mode']=='default' and not matches[0].get('default')):
        raise HTTPException(409,'Confira a impressora instalada, a porta e o padrão do Windows.')
    if re.search(r'pdf|xps|onenote|fax|portprompt|file:|nul:|[\x00-\x1f]', selection['name']+' '+selection['port'],re.I):
        raise HTTPException(422,'Selecione uma impressora térmica física.')


def notify(cur, payload):
    report = payload.model_dump(mode='json')
    report.pop('test_print_result', None)
    now = datetime.now(timezone.utc).timestamp()
    report['seen'] = now
    stations = collectors(cur, now)
    stations[str(report['station'])] = report
    stations = {
        key: value for key, value in stations.items()
        if now - float(value.get('seen') or 0) <= STATION_RETENTION_SECONDS
    }
    save(cur, COLLECTORS, {'stations': stations})
    save(cur, INVENTORY, report)
    return {'selection': read(cur, SELECTION), 'server_time': now}


def active(cur, query):
    selected = read(cur, SELECTION)
    if not selected:
        if query.get("station"):
            raise HTTPException(409,'Configure a impressora antes de iniciar.')
        return False  # compatibilidade com o coletor anterior
    if selected['mode']=='paused' or str(query.get("station") or '') != str(selected['station']):
        raise HTTPException(409,'Impressão pausada ou computador diferente.')
    if query.get("revision") != selected.get("revision"):
        raise HTTPException(409,"A escolha mudou. Atualize a impressora.")
    validate(selected, collectors(cur))
    return True
