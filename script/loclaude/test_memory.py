import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory


class Recall(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        memory.encoder()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = patch.object(memory, "ROOT", Path(folder.name))
        root.start()
        self.addCleanup(root.stop)
        self.db = memory.connect()
        self.addCleanup(self.db.close)

    def test_context(self):
        robot = "I own a Unitree Go2 and a robot arm"
        job = "I am interested in a career in aerospace engineering"
        memory.consolidate(self.db, robot + ". " + job + ".")
        for prompt, expected in [("What can I do with my robots?", [robot]),
                                 ("What are my career interests?", [job]),
                                 ("My tests are broken", []), ("What is my favorite food?", [])]:
            self.assertEqual(memory.recall(self.db, prompt, "test", False).get("facts", []), expected)
        self.db.execute("insert into preferences values('recall',0)")
        self.assertEqual(memory.recall(self.db, "What are my career interests?", "test", True), {})

    def test_capture(self):
        for text in ["I have a problem.", "I own a robot?", "Remember my password is xyz", "Don't save this. I own a robot."]:
            self.assertEqual(memory.extract(text), [])
        for text in ["I own a Unitree Go2.", "I own a Unitree Go2.", "I sold my Unitree Go2."]:
            memory.consolidate(self.db, text)
        self.assertEqual(self.db.execute("select text from notes").fetchall(), [("I sold my Unitree Go2",)])


if __name__ == "__main__":
    unittest.main()
