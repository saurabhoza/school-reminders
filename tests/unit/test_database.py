import os
import unittest
from unittest.mock import patch

from school_reminders.database import connect_database


class DatabaseConnectionTests(unittest.TestCase):
    def test_prefers_process_environment_over_local_files(self):
        url = "postgresql://process.example.com/school"
        with (
            patch.dict(os.environ, {"SUPABASE_DB_URL": url}),
            patch("school_reminders.database.local_secret_path") as local_path,
            patch("school_reminders.database.read_local_env") as local_env,
            patch("psycopg.connect") as connect,
        ):
            self.assertIs(connect_database(), connect.return_value)

        local_path.assert_not_called()
        local_env.assert_not_called()
        connect.assert_called_once_with(url, connect_timeout=15)

    def test_uses_dotenv_when_the_python_config_file_is_absent(self):
        url = "postgresql://dotenv.example.com/school"
        with (
            patch.dict(os.environ, {"SUPABASE_DB_URL": ""}),
            patch("school_reminders.database.local_secret_path") as local_path,
            patch("school_reminders.database.read_local_env", return_value={"SUPABASE_DB_URL": url}),
            patch("psycopg.connect") as connect,
        ):
            local_path.return_value.is_file.return_value = False
            self.assertIs(connect_database(), connect.return_value)

        connect.assert_called_once_with(url, connect_timeout=15)
