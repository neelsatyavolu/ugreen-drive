import sys
from pathlib import Path

import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import mcp_auth  # noqa: E402
import mcp_pdf  # noqa: E402
import mcp_tools as tools  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
    share = tmp_path / "Documents"
    share.mkdir()
    (share / "notes.txt").write_text("hello")
    (share / "Taxes").mkdir()
    (share / "#recycle").mkdir()
    (share / "#recycle" / "old.txt").write_text("gone")
    monkeypatch.setattr(tools, "share_path", lambda s: share)
    # Like the real one: an unknown share falls back to the default.
    monkeypatch.setattr(tools, "normalize_share_for_user", lambda s, *a: s if s in ("Documents", "~alex") else "Documents")
    monkeypatch.setattr(tools, "list_shares_for_user", lambda *a: [
        {"id": "Documents", "name": "Documents", "can_read": True, "can_write": True},
        {"id": "~alex", "name": "Personal", "can_read": True, "can_write": True},
        {"id": "Private", "name": "Private", "can_read": False},
    ])
    return share


@pytest.fixture
def sign_in():
    tokens = []

    def go(*scopes):
        access = AccessToken(token="t", client_id="c", scopes=list(scopes),
                             claims={"username": "alex", "uid": 1001, "gid": 100})
        tokens.append(auth_context_var.set(AuthenticatedUser(access)))

    yield go
    for token in reversed(tokens):
        auth_context_var.reset(token)


@pytest.fixture
def reader(sign_in):
    sign_in(mcp_auth.READ)


@pytest.fixture
def editor(sign_in):
    sign_in(mcp_auth.READ, mcp_auth.CHANGE)


def test_needs_a_sign_in(root):
    with pytest.raises(ToolError):
        tools.list_drives()


def test_list_drives_hides_personal_and_unreadable(root, reader):
    assert [d["id"] for d in tools.list_drives()["drives"]] == ["Documents"]


@pytest.mark.parametrize("share", ["~alex", "Secret", "", " "])
def test_other_shares_are_refused_not_swapped(root, reader, share):
    with pytest.raises(ToolError, match="No such shared folder"):
        tools.list_folder(share)


def test_list_folder_hides_recycle_and_pages(root, reader, monkeypatch):
    monkeypatch.setattr(tools, "PAGE_SIZE", 1)
    first = tools.list_folder("Documents")
    assert [i["name"] for i in first["items"]] == ["Taxes"]
    assert first["items"][0]["modified"].startswith("20")
    assert first["total"] == 2 and first["next_offset"] == 1
    second = tools.list_folder("Documents", offset=1)
    assert [i["name"] for i in second["items"]] == ["notes.txt"]
    assert second["next_offset"] is None


def test_search_skips_recycle(root, reader):
    assert tools.search_files("Documents", "old")["results"] == []
    found = tools.search_files("Documents", "notes")["results"][0]
    assert found["path"] == "notes.txt" and found["size"] == 5 and found["modified"].startswith("20")


@pytest.mark.parametrize("path", ["#recycle/old.txt", "./#recycle/old.txt", "//#recycle//old.txt", "link/old.txt", "#RECYCLE/old.txt"])
def test_recycle_is_refused_however_it_is_spelled(root, reader, path):
    (root / "link").symlink_to(root / "#recycle")
    with pytest.raises(ToolError):
        tools.read_file("Documents", path)


@pytest.mark.parametrize("path", ["../secret.txt", "Taxes/../../secret.txt", "out/secret.txt"])
def test_paths_stay_inside_the_share(root, reader, path):
    (root.parent / "secret.txt").write_text("secret")
    (root / "out").symlink_to(root.parent)
    with pytest.raises(ToolError) as e:
        tools.read_file("Documents", path)
    assert str(root.parent) not in str(e.value)


def test_missing_share_root_does_not_name_the_path(root, reader, monkeypatch):
    monkeypatch.setattr(tools, "share_path", lambda s: root / "nope")
    with pytest.raises(ToolError) as e:
        tools.list_folder("Documents")
    assert "nope" not in str(e.value)


def test_long_text_in_parts_keeps_every_character(root, reader, monkeypatch):
    monkeypatch.setattr(tools, "READ_BYTES", 10)
    body = "añb€c😀" * 7
    (root / "long.txt").write_text(body, encoding="utf-8")
    offset, seen = 0, ""
    for _ in range(100):
        text = tools.read_file("Documents", "long.txt", offset=offset)[1]
        part, more, rest = text.partition("\n\n[More to read")
        seen += part
        if not more:
            break
        offset = int(rest.split("offset=")[1].rstrip("]"))
    assert seen == body


def test_empty_and_legacy_encoded_text(root, reader):
    (root / "empty.txt").write_bytes(b"")
    (root / "old.csv").write_bytes("café".encode("cp1252"))
    assert tools.read_file("Documents", "empty.txt")[1] == ""
    assert tools.read_file("Documents", "old.csv")[1] == "café"


def test_binary_file_gives_details_only(root, reader):
    (root / "app.bin").write_bytes(b"\0\1\2" * 100)
    out = tools.read_file("Documents", "app.bin")
    assert len(out) == 1 and "can't be read" in out[0]


def test_image_is_scaled_down(root, reader):
    Image.new("RGB", (4000, 1000), "red").save(root / "wide.jpg")
    image = tools.read_file("Documents", "wide.jpg")[1]
    import io
    assert Image.open(io.BytesIO(image.data)).size == (1568, 392)


def test_broken_image_and_pdf_are_plain_errors(root, reader):
    (root / "bad.png").write_bytes(b"not an image")
    (root / "bad.pdf").write_bytes(b"not a pdf")
    for name in ("bad.png", "bad.pdf"):
        with pytest.raises(ToolError, match="Couldn't"):
            tools.read_file("Documents", name)


def _pdf(path, texts):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(300, 300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode() if text else b"")
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)


def test_pdf_text_by_page(root, reader, monkeypatch):
    _pdf(root / "doc.pdf", ["Alpha", "Beta"])
    monkeypatch.setattr(tools, "PDF_MAX_PAGES", 1)
    first = tools.read_file("Documents", "doc.pdf")[1]
    assert "Alpha" in first and "Beta" not in first and f"offset={mcp_pdf.PAGE_STRIDE}]" in first
    assert "Beta" in tools.read_file("Documents", "doc.pdf", offset=mcp_pdf.PAGE_STRIDE)[1]


def test_long_pdf_page_continues(root, reader, monkeypatch):
    _pdf(root / "long.pdf", ["ABCDEFGHIJ", "KL"])
    monkeypatch.setattr(tools, "READ_BYTES", 4)
    offset, seen = 0, ""
    for _ in range(20):
        body, more, rest = tools.read_file("Documents", "long.pdf", offset=offset)[1].partition("\n\n[More to read")
        seen += "".join(line for line in body.split("\n") if not line.startswith("[Page"))
        if not more:
            break
        offset = int(rest.split("offset=")[1].rstrip("]"))
    assert seen == "ABCDEFGHIJKL"


def test_stuck_pdf_is_stopped(root, reader, monkeypatch, tmp_path):
    script = tmp_path / "stuck.py"
    script.write_text("import time; time.sleep(60)")
    monkeypatch.setattr(tools, "_PDF_SCRIPT", script)
    monkeypatch.setattr(tools, "PDF_BUDGET_S", 1)
    _pdf(root / "doc.pdf", ["x"])
    with pytest.raises(ToolError, match="too long"):
        tools.read_file("Documents", "doc.pdf")


def test_share_that_is_read_only_in_ugos_stays_so(root, editor, monkeypatch):
    monkeypatch.setattr(tools, "list_shares_for_user", lambda *a: [{"id": "Documents", "can_read": True, "can_write": False}])
    for call in (
        lambda: tools.write_text_file("Documents", "new.txt", "x"),
        lambda: tools.create_folder("Documents", "New"),
        lambda: tools.rename_item("Documents", "notes.txt", "b.txt"),
        lambda: tools.move_item_to("Documents", "notes.txt", "Taxes"),
    ):
        with pytest.raises(ToolError, match="only read"):
            call()
    assert (root / "notes.txt").exists() and not (root / "new.txt").exists()
    assert "hello" in tools.read_file("Documents", "notes.txt")


def test_scanned_pdf_says_so(root, reader):
    _pdf(root / "scan.pdf", [""])
    assert "scanned" in tools.read_file("Documents", "scan.pdf")[1]


def test_large_media_is_refused(root, reader, monkeypatch):
    monkeypatch.setattr(tools, "MEDIA_MAX_BYTES", 3)
    (root / "big.pdf").write_bytes(b"%PDF-")
    with pytest.raises(ToolError, match="50 MB"):
        tools.read_file("Documents", "big.pdf")


def test_read_only_connection_cannot_change_anything(root, reader):
    before = sorted(p.relative_to(root) for p in root.rglob("*"))
    for call in (
        lambda: tools.write_text_file("Documents", "new.txt", "x"),
        lambda: tools.create_folder("Documents", "New"),
        lambda: tools.rename_item("Documents", "notes.txt", "b.txt"),
        lambda: tools.move_item_to("Documents", "notes.txt", "Taxes"),
    ):
        with pytest.raises(ToolError, match="read only"):
            call()
    assert sorted(p.relative_to(root) for p in root.rglob("*")) == before


def test_write_refuses_then_overwrites(root, editor):
    with pytest.raises(ToolError, match="already exists"):
        tools.write_text_file("Documents", "notes.txt", "new")
    assert (root / "notes.txt").read_text() == "hello"
    tools.write_text_file("Documents", "notes.txt", "new", overwrite=True)
    assert (root / "notes.txt").read_text() == "new"


def test_write_size_limit(root, editor):
    with pytest.raises(ToolError, match="1 MB"):
        tools.write_text_file("Documents", "big.txt", "x" * (1024 * 1024 + 1))
    assert not (root / "big.txt").exists()


def test_create_rename_move(root, editor):
    tools.create_folder("Documents", "Taxes/2026")
    tools.rename_item("Documents", "notes.txt", "todo.txt")
    assert tools.move_item_to("Documents", "todo.txt", "Taxes/2026")["path"] == "Taxes/2026/todo.txt"
    assert (root / "Taxes/2026/todo.txt").read_text() == "hello"


def test_taken_names_are_kept(root, editor):
    (root / "Taxes" / "notes.txt").write_text("other")
    (root / "b.txt").write_text("b")
    with pytest.raises(ToolError):
        tools.move_item_to("Documents", "notes.txt", "Taxes")
    with pytest.raises(ToolError):
        tools.rename_item("Documents", "notes.txt", "b.txt")
    assert (root / "Taxes" / "notes.txt").read_text() == "other"
    assert (root / "b.txt").read_text() == "b"


def test_changes_cannot_reach_the_recycle_bin(root, editor):
    (root / "link.txt").symlink_to(root / "#recycle" / "old.txt")
    for call in (
        lambda: tools.move_item_to("Documents", "notes.txt", "#recycle"),
        lambda: tools.move_item_to("Documents", "#recycle", "Taxes"),
        lambda: tools.rename_item("Documents", "Taxes", "#recycle"),
        lambda: tools.create_folder("Documents", "Taxes/#recycle"),
        lambda: tools.write_text_file("Documents", "#recycle/x.txt", "x"),
        lambda: tools.write_text_file("Documents", "link.txt", "x", overwrite=True),
    ):
        with pytest.raises(ToolError):
            call()
    assert (root / "#recycle" / "old.txt").read_text() == "gone"
    assert (root / "notes.txt").exists()


def test_change_log_has_no_file_names(root, editor, caplog):
    with caplog.at_level("INFO", logger="uvicorn.error"):
        tools.create_folder("Documents", "Secret plans")
    assert "create_folder by alex: ok" in caplog.text
    assert "Secret plans" not in caplog.text
