from tests import test_pipeline as base
from unittest import TestCase
from core.storage import *
from core.metrics import export_run
import json

class EpochExport(TestCase):
    setUp=base.Lab.setUp
    entry=base.Lab.entry
    add=base.Lab.add
    trial=base.Lab.trial
    def test_epoch_export_contains_actual_calls_without_gold_leak(self):
        d=self.db
        self.add(1)
        freeze(d)
        rid=self.trial('dev')
        output=self.p/'epoch'
        export_run(d,rid,output)
        row=json.loads((output/'epoch_dev_PRIVATE.jsonl').read_text(encoding='utf-8').splitlines()[0])
        self.assertEqual(row['split'],'dev')
        self.assertEqual(row['expected'],'Закрытый ключ 1')
        self.assertTrue(row['prompt']['exact_calls_available'])
        self.assertEqual(row['prompt']['calls'][0]['user'],self.engine.calls[0]['prompt'])
        self.assertEqual(row['prompt']['calls'][0]['system'],self.engine.calls[0]['system'])
        self.assertNotIn(row['expected'],row['prompt']['calls'][0]['user'])
        self.assertIsNotNone(row['model_answer'])
    def test_no_optimization_file_for_validation_test(self):
        d=self.db
        for i in range(1,9):self.add(i,cid='D0'+str(i))
        freeze(d)
        for scope in ('val','test'):
            rid=self.trial(scope)
            output=self.p/scope
            export_run(d,rid,output)
            self.assertFalse((output/'epoch_dev_PRIVATE.jsonl').exists())
