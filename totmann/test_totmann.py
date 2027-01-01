import importlib.util, json, pathlib, tempfile, unittest
s = importlib.util.spec_from_file_location("t", pathlib.Path(__file__).with_name("totmann.py"))
t = importlib.util.module_from_spec(s); s.loader.exec_module(t)
H = 3600
N = 1_800_000_000


def job(alter, label=None, grenze=40):
    return [("J", grenze, lambda: N - alter * H, label)]


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); t.STAND = pathlib.Path(self.d.name) / "stand.json"; self.post = []
    def tearDown(self): self.d.cleanup()
    def lauf(self, jobs, plus=0, code=lambda l: 0, ok=True):
        return t.lauf(jobs, N + plus * H, code, lambda x: self.post.append(x) or ok)
    def test_frisch_ist_still(self):
        self.lauf(job(39)); self.assertEqual(self.post, []); self.assertIsNone(t.hook(N + H))
    def test_ueberfaellig(self): self.assertIn("J", t.pruefen(job(41), N))
    def test_exitcode(self): self.assertIn("Fehler 2", t.pruefen(job(1, "x"), N, lambda l: 2)["J"])
    def test_nicht_geladen(self): self.assertIn("nicht geladen", t.pruefen(job(1, "x"), N, lambda l: "nicht geladen")["J"])
    def test_spur_fehlt(self):
        self.assertIn("nicht lesbar", t.pruefen([("J", 1, lambda: open("/gibt/es/nicht"), None)], N)["J"])
    def test_karenz_einmal_dann_woechentlich(self):
        for h in (0, 1, 2): self.lauf(job(50), h)
        self.assertEqual(self.post, [])
        for h in (3, 4, 50): self.lauf(job(50), h)
        self.assertEqual(len(self.post), 1)
        self.lauf(job(50), 3 + 7 * 24); self.assertEqual(len(self.post), 2)
    def test_nachgeholt_nach_schlaf_ist_still(self):
        self.lauf(job(50)); self.lauf(job(0), 1); self.assertEqual(self.post, [])
    def test_entwarnung(self):
        self.lauf(job(50)); self.lauf(job(50), 3); self.lauf(job(-4), 4)
        self.assertIn("läuft wieder", self.post[-1])
    def test_versand_scheitert(self):
        self.lauf(job(50)); self.assertEqual(self.lauf(job(50), 3, ok=False), 1)
        self.lauf(job(50), 4); self.assertEqual(len(self.post), 2)
    def test_hook_warnt_wenn_totmann_steht(self):
        self.assertIn("ohne Stand", t.hook(N)); self.lauf(job(1)); self.assertIn("still", t.hook(N + 27 * H))


unittest.main()
