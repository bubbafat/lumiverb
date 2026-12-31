"""Phone backup (ADR-027): an iPhone's photos and videos, byte for byte, into a library's own folder.

Lumiverb reads originals and never writes them (ADR-016 principle 1). This is the one exception, and all of it is in
this package: a new file is added to the folder of the library a server admin chose, and nothing there is ever
overwritten, renamed or deleted.

- settings.py: whether it's on, into which library, and how long a half-sent file is kept.
- hashes.py: how the phone and the server say a file is the same.
- names.py: what a file is called here.
- landing.py: the library's folder on the disk, the only code that writes there.
- record.py: the database's side, one row for each original a phone has sent or is sending.
- arriving.py: a request's bytes, as they come in.
- finishing.py: from every byte here to a file at its own name, checked against the disk.
"""
