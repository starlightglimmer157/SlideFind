PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE collections(id INTEGER PRIMARY KEY, root TEXT UNIQUE NOT NULL);
CREATE TABLE documents(id INTEGER PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
  content_hash TEXT NOT NULL, fingerprint TEXT NOT NULL,
  file_type TEXT NOT NULL, title TEXT NOT NULL, metadata TEXT NOT NULL,
  UNIQUE(collection_id, content_hash));
CREATE TABLE files(id INTEGER PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES collections ON DELETE CASCADE,
  document_id INTEGER REFERENCES documents ON DELETE SET NULL,
  path TEXT NOT NULL, size INTEGER, mtime_ns INTEGER,
  status TEXT NOT NULL, error TEXT, UNIQUE(collection_id, path));
CREATE TABLE units(id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES documents ON DELETE CASCADE,
  number INTEGER NOT NULL, kind TEXT NOT NULL);
CREATE TABLE unit_fields(unit_id INTEGER REFERENCES units ON DELETE CASCADE,
  field TEXT, text TEXT NOT NULL, length INTEGER NOT NULL,
  PRIMARY KEY(unit_id, field));
CREATE TABLE terms(id INTEGER PRIMARY KEY, space TEXT, term TEXT,
  UNIQUE(space, term));
CREATE TABLE postings(term_id INTEGER REFERENCES terms,
  unit_id INTEGER REFERENCES units ON DELETE CASCADE,
  field TEXT, positions BLOB NOT NULL,
  PRIMARY KEY(term_id, unit_id, field)) WITHOUT ROWID;
CREATE INDEX postings_unit ON postings(unit_id);
CREATE INDEX units_document ON units(document_id);
