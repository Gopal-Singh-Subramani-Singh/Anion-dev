import os
import unittest

from assistant.pinned_files import (
    build_pinned_file_context,
    chunk_text,
    compute_tfidf_scores,
)


class TestPinnedFiles(unittest.TestCase):
    def test_chunk_text(self):
        text = "A" * 5000
        chunks = chunk_text(text, chunk_size=3000, overlap=400)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(chunks[0]), 3000)
        # Second chunk starts at 3000 - 400 = 2600. 5000 - 2600 = 2400
        self.assertEqual(len(chunks[1]), 2400)

    def test_compute_tfidf(self):
        query = "hello world"
        chunks = [
            "this is a completely irrelevant chunk",
            "hello there, how is the world today",
            "world world world world hello"
        ]
        scores = compute_tfidf_scores(query, chunks)
        # Third chunk has most occurrences
        self.assertTrue(scores[2] > scores[1] > scores[0])

    def test_build_pinned_file_context(self):
        # Create a temp file
        test_file = "/tmp/test_pin.txt"
        with open(test_file, "w") as f:
            f.write("small file content hello world")

        ctx = build_pinned_file_context("world", [test_file])
        self.assertIn("small file content", ctx)
        self.assertIn("test_pin.txt", ctx)

        os.remove(test_file)

if __name__ == "__main__":
    unittest.main()
