import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import curator as c
import memory


class Review(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for key, value in [("ROOT", root), ("CHATS", root / "history.db"), ("embed", lambda _: memory_vector)]:
            mock = patch.object(memory, key, value)
            mock.start()
            self.addCleanup(mock.stop)
        self.db = memory.connect()
        self.addCleanup(self.db.close)
        chats = sqlite3.connect(memory.CHATS)
        chats.executescript("""
            create table session_message(id,session_id,type,data);
            create table session_v2(id,parent_id);
            insert into session_v2 values('a',null);
            insert into session_message values('1','a','user','{"text":"Which robotics internships are open?"}'),
            ('2','a','user','{"text":"Find robotics companies hiring interns"}'),
            ('3','a','assistant','{"text":"I own a robot."}'),
            ('4','a','user','{"text":"Do not save my career interests"}');
        """)
        chats.close()
        c.enqueue(self.db, ["1","2","3","4"])

    def test_review(self):
        changes = [dict(fact="I have shown interest in robotics", evidence=[1,2], kind="interest")]
        with patch.object(c.time, "sleep"), patch.object(c.manager,"owned",return_value=True), patch.object(
                c, "available", return_value={"model":"qwen"}), patch.object(c,"generate",return_value=changes) as gen:
            c.run(self.db)
            self.assertEqual(len(gen.call_args.args[1]),2)
            self.assertEqual(self.db.execute("select text,source from notes").fetchall(), [(changes[0]["fact"],"curated")])
            self.assertFalse(c.enqueue(self.db,[]))
            c.run(self.db)
            gen.assert_called_once()

    def test_guardrails(self):
        messages = [dict(text="My GPU is now a 5080",new=True)]
        notes = {1:dict(text="My GPU is a 3070",source="manual")}
        self.db.execute("insert into notes values(1,'My GPU is a 3070','manual',null)")
        correction = dict(fact="My GPU is a 5080", evidence=[1], kind="direct", replace=1)
        c.apply(self.db,[correction,dict(fact="I have shown interest in GPU", evidence=[1,1],kind="interest"),
                         dict(fact="I own a robot",evidence=[9],kind="direct")],messages,notes)
        self.assertEqual(self.db.execute("select text from notes").fetchall(), [("My GPU is a 3070",)])
        self.db.execute("update notes set source='auto'")
        notes[1]["source"]="auto"
        c.apply(self.db,[correction],messages,notes)
        self.assertEqual(self.db.execute("select text from notes").fetchall(), [("My GPU is a 5080",)])

    def test_disabled(self):
        self.db.execute("insert into preferences values('curate',0)")
        self.db.commit()
        self.assertFalse(c.enqueue(self.db,["5"]))
        with patch.object(c, "generate") as generate:
            c.run(self.db)
            generate.assert_not_called()

    def test_busy(self):
        with patch.object(c.manager, "read",return_value=dict(model="qwen",used=0)), patch.object(
                c.manager,"owned",return_value=True), patch.object(c.manager,"api",return_value=[dict(is_processing=True)]):
            self.assertIsNone(c.available())


memory_vector = memoryview(b"test")
