import json
import re
from pathlib import Path
from aas import db, service
from test_api import sale

def test_catalog_matches_browser():
    root = Path(__file__).resolve().parents[2]
    canonical = json.loads((root/'cloud/aas/vehicle_catalog.json').read_text())
    html = (root/'app/index.html').read_text()
    assert json.loads(re.search(r'const vehicleCatalog = (\{.*?\});',html).group(1)) == canonical
    assert len(service.VEHICLE_CLASSES) == len(canonical)
    assert set(canonical.values()) == {'motorcycle','sedan','mpv','suv','van'}
    for model, kind in {'Honda Click 125':'motorcycle','Honda Civic':'sedan','Toyota Innova':'mpv','Nissan Terra':'suv','Toyota Hiace':'van'}.items():
        assert service.VEHICLE_CLASSES[service.vehicle_model_key(model)] == kind

def test_new_model_and_unlisted_guard(env):
    db.set_setting(env.conn, 'password_only', '1')
    assert service.check_receipt(env.conn,sale(model='Toyota Camry'))['ok']
    for model in ('Nissan Terra','Honda Click 125','Toyota Hiace','Toyota Innova','Unlisted vehicle'):
        result=service.check_receipt(env.conn,sale(model=model))
        assert not result['ok'] and 'Vehicle model' in result['reason']
