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

def test_owner_requested_classifications():
    requested = {
        'mpv': ['Hyundai Tucson', 'Suzuki Jimny', 'Toyota Innova', 'Toyota Innova Zenix', 'Suzuki Carry',
                'Suzuki Multicab', 'Suzuki Minivan/Transformer', 'Multicab Pickup', 'Multicab Transformer',
                'Multicab Passenger Type', 'Multicab Closed Van'],
        'suv': ['Honda CR-V', 'Toyota Hilux', 'Toyota Fortuner', 'Toyota Land Cruiser', 'Toyota Prado',
                'Ford Ranger', 'Ford Everest', 'Mitsubishi Strada', 'Mitsubishi Triton',
                'Mitsubishi Montero Sport', 'Nissan Navara', 'Nissan Terra', 'Isuzu D-Max', 'Isuzu mu-X'],
        'van': ['Kia Carnival', 'Toyota Hiace', 'Toyota Grandia', 'Toyota Super Grandia', 'Nissan Urvan',
                'Hyundai Starex', 'Hyundai Staria', 'Foton Traveller', 'Maxus G10', 'Maxus V80'],
    }
    for kind, models in requested.items():
        for model in models:
            assert service.VEHICLE_CLASSES[service.vehicle_model_key(model)] == kind, model

def test_catalog_expansion_20261220():
    root = Path(__file__).resolve().parents[2]
    added = json.loads((Path(__file__).with_name('catalog_expansion_20261220.json')).read_text())
    canonical = json.loads((root/'cloud/aas/vehicle_catalog.json').read_text())
    # Owner review 2026-12-20: "Ora Good Cat" is the same car as "Ora 03" (alias, not a separate entry);
    # "DFSK Glory S560" is held back until Philippine-market evidence is found.
    excluded = {'Ora Good Cat', 'DFSK Glory S560'}
    assert len(added) == 171 and excluded <= set(added) and len(canonical) == 221 + 171 - len(excluded)
    assert not excluded & set(canonical)
    added = {m: k for m, k in added.items() if m not in excluded}
    for model, kind in added.items():
        assert canonical[model] == kind, model
        assert service.VEHICLE_CLASSES[service.vehicle_model_key(model)] == kind, model
    html = (root/'app/index.html').read_text()
    assert "'Mercedes-Benz','Lynk & Co']" in html   # brand of "Lynk & Co 03" is "Lynk & Co", not "Lynk"


def test_ora_good_cat_alias_and_held_back_model(env):
    db.set_setting(env.conn, 'password_only', '1')
    assert service.check_receipt(env.conn, sale(model='Ora 03', vehicleType='sedan'))['ok']
    assert service.check_receipt(env.conn, sale(model='Ora Good Cat', vehicleType='sedan'))['ok']
    wrong = service.check_receipt(env.conn, sale(model='Ora Good Cat', vehicleType='mpv'))
    assert not wrong['ok'] and 'Vehicle model' in wrong['reason']
    held = service.check_receipt(env.conn, sale(model='DFSK Glory S560', vehicleType='mpv'))
    assert not held['ok'] and 'Vehicle model' in held['reason']
