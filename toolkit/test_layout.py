import unittest,tempfile
from pathlib import Path
from layout import WORK,DIRS,CO,BOOKS,verify,save,locate
from layout_guard import guard

class FolderRules(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r=Path(tmp.name)
        save(self.r/'项目.json',{'layout':'1.0'})
        for d in DIRS:(self.r/WORK/d).mkdir(parents=True)
        for name in BOOKS:(self.r/WORK/DIRS[1]/name).touch()

    def test_no_duplicates(self):
        verify(self.r)
        (self.r/BOOKS[0]).touch()
        with self.assertRaises(ValueError):verify(self.r)

    def test_role(self):
        guard(self.r,'总审',[dict(dir=WORK+'/'+DIRS[6])])
        for d in [DIRS[1],'4.3_质量复核',DIRS[6]+'/../'+DIRS[0]]:
            with self.assertRaises(ValueError):guard(self.r,'总审',[dict(dir=WORK+'/'+d)])

    def test_receipt(self):
        p=self.r/CO/'8_协作草稿/TD-0001/回执.md'
        p.parent.mkdir(parents=True)
        p.touch()
        guard(self.r,'总审',[],'TD-0001',p)
        with self.assertRaises(ValueError):guard(self.r,'总审',[],'TD-0002',p)

    def test_legacy(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t)
            (r/'初始化.json').touch()
            self.assertEqual(locate(r)[1],r)
            guard(r,'总审',[])

