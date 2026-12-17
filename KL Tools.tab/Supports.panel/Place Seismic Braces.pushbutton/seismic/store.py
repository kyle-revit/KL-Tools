# -*- coding: utf-8 -*-
"""One seismic rule set per project, saved in the Revit model (Extensible
Storage on a DataStorage element), plus JSON export/import."""
import io

from Autodesk.Revit.DB import FilteredElementCollector, Transaction
from Autodesk.Revit.DB.ExtensibleStorage import (AccessLevel, DataStorage, Entity,
                                                 Schema, SchemaBuilder)
from System import Guid, String

from seismic import rules

SCHEMA_GUID = Guid('6f1c2a7e-3b9d-4c55-9a51-2d7e5b0c9a41')
FIELD = 'Json'


def _schema():
    s = Schema.Lookup(SCHEMA_GUID)
    if s is not None:
        return s
    b = SchemaBuilder(SCHEMA_GUID)
    b.SetSchemaName('FabSeismicBraceRules')
    b.SetReadAccessLevel(AccessLevel.Public)
    b.SetWriteAccessLevel(AccessLevel.Public)
    b.AddSimpleField(FIELD, String)
    return b.Finish()


def _storage(doc, schema):
    for ds in FilteredElementCollector(doc).OfClass(DataStorage):
        try:
            if ds.GetEntity(schema).IsValid():
                return ds
        except Exception:
            continue
    return None


def load(doc):
    """(settings, saved_in_model)."""
    schema = _schema()
    ds = _storage(doc, schema)
    if ds is None:
        return rules.merged(None), False
    try:
        return rules.loads(ds.GetEntity(schema).Get[String](FIELD)), True
    except Exception:
        return rules.merged(None), False


def save(doc, settings):
    schema = _schema()
    t = Transaction(doc, 'Save Seismic Brace Rules')
    t.Start()
    try:
        ds = _storage(doc, schema) or DataStorage.Create(doc)
        ent = Entity(schema)
        ent.Set[String](FIELD, rules.dumps(settings))
        ds.SetEntity(ent)
        t.Commit()
    except Exception:
        t.RollBack()
        raise


def export_file(path, settings):
    with io.open(path, 'w', encoding='utf-8') as f:
        f.write(u'%s' % rules.dumps(settings))


def import_file(path):
    with io.open(path, 'r', encoding='utf-8-sig') as f:
        return rules.validate(rules.loads(f.read()))
