CREATE TABLE IF NOT EXISTS catalogue_path_settings (
    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
    root_from_catalogue TEXT NOT NULL,
    legacy_root TEXT
);
