import os
import tempfile
import unittest

import tickets


class TestTickets(unittest.TestCase):
    def setUp(self):
        fd, tickets.DB = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        tickets.init(tickets.DB)

    def tearDown(self):
        os.remove(tickets.DB)

    def test_sells_up_to_capacity(self):
        codes = [tickets.reserve({"event": "jazz-night", "user": f"u{i}"})[0] for i in range(5)]
        self.assertEqual(codes, [200, 200, 200, 409, 409])

    def test_one_vote_per_user(self):
        self.assertEqual(tickets.vote({"user": "ana", "choice": "a"})[0], 200)
        self.assertEqual(tickets.vote({"user": "ana", "choice": "b"})[0], 409)


if __name__ == "__main__":
    unittest.main()
