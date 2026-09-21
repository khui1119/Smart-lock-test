from pathlib import Path
from automation.cloud_database import connect_database, migrate_sqlite

def test_sqlite_adapter_and_migration(tmp_path):
    src=tmp_path/'old.sqlite'; import sqlite3
    c=sqlite3.connect(src); c.executescript("create table users(id integer primary key,name text,salt text,password text); create table agents(id text,user integer,token text,name text); create table history(id text,user integer,path text,created real,state text);")
    c.execute('insert into users values(7,"a","s","p")'); c.commit(); c.close()
    db=connect_database(tmp_path/'target'); assert migrate_sqlite(src,db)==1
    row=db.execute('select * from users').fetchone(); assert row['id']==7 and row['role']=='user'; db.close()


def test_mysql_adapter_uses_cursor_and_does_not_replay_failures():
    import pytest
    from automation.cloud_database import Database
    calls = []
    class Cursor:
        description = [("id",)]
        def execute(self, sql, args):
            calls.append((sql, args))
            if args == ("fail",): raise OSError("connection lost")
        def fetchall(self): return [{"id": 5}]
        def close(self): calls.append("closed")
    class Connection:
        def cursor(self): return Cursor()
        def ping(self, reconnect): calls.append(("ping", reconnect))
    database = Database(Connection(), "mysql")
    assert database.execute("SELECT id FROM users WHERE name=?", ("test",)).fetchone()["id"] == 5
    assert ("SELECT id FROM users WHERE name=%s", ("test",)) in calls
    with pytest.raises(OSError): database.execute("INSERT INTO users(name) VALUES(?)", ("fail",))
    assert sum(isinstance(c, tuple) and c[0].startswith("INSERT") for c in calls) == 1
    assert calls[-1] == "closed"


def test_failed_legacy_migration_rolls_back_all_rows(tmp_path):
    import sqlite3
    import pytest
    source = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(source)
    conn.executescript("CREATE TABLE users(id INTEGER,name TEXT,salt TEXT,password TEXT); CREATE TABLE agents(id TEXT,user INTEGER,token TEXT,name TEXT); CREATE TABLE history(id TEXT,user INTEGER,path TEXT,created REAL,state TEXT);")
    conn.execute("INSERT INTO users VALUES(1,'first','salt','hash')")
    conn.execute("INSERT INTO users VALUES(2,'first','salt','hash')")
    conn.commit(); conn.close()
    target = connect_database(tmp_path / "target")
    try:
        with pytest.raises(sqlite3.IntegrityError): migrate_sqlite(source, target)
        assert target.execute("SELECT * FROM users").fetchone() is None
        with sqlite3.connect(source) as verify:
            assert verify.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2
    finally: target.close()
