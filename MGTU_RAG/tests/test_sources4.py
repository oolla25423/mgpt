from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import json, zipfile
from core import storage as st
from sources import from_crawler,synthesis
class SourceTests(TestCase):
    def test_import_hash_dup_and_pack(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            f=root/'objects'/'a.txt';f.parent.mkdir()
            f.write_text('Результат теста источника',encoding='utf-8')
            m=root/'export'/'manifest.jsonl';m.parent.mkdir()
            row=dict(url='https://www.magtu.ru/file1',object_path='objects/a.txt',access_scope='public_candidate',sha256=st.h(f.read_bytes()))
            m.write_text(''.join(st.js(x)+'\n' for x in [row,dict(row,url='https://www.magtu.ru/file2'),dict(row,sha256='x'),dict(row,object_path='../private'),dict(row,access_scope='personal')]),encoding='utf-8')
            self.assertEqual(from_crawler(m,root/'out',1050,110),dict(files=1,skipped=3,duplicates=1,fragments=1))
            meta=synthesis(root/'out'/'corpus',root/'pack')
            with zipfile.ZipFile(meta['file']) as z:
                self.assertIsNone(z.testzip())
                manifest=json.loads(z.read('manifest.json'))
                for n,h in manifest['sha256'].items():self.assertEqual(st.h(z.read(n)),h)
                z.extractall(root/'tmp')
            st.init(root/'home')
            with closing(st.connect(root/'home')) as db:
                st.ingest(db,root/'tmp'/'fragments')
                self.assertEqual(meta['snapshot'],st.get(db,'snapshot'))
