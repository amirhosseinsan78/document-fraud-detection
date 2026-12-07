import json
import sqlite3
from contextlib import closing

from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from euroid_forensics.storage.case_repository import CaseRepository
from euroid_forensics.ui.ktp_intake import KtpIntakeDialog


def test_ktp_submits_one_photo_to_persistent_queue(qtbot, tmp_path, monkeypatch):
    path = tmp_path / "cases.sqlite3"
    repository = CaseRepository(path)
    dialog = KtpIntakeDialog(repository)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.country.setCurrentIndex(1)
    dialog.document.setCurrentIndex(1)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "NIK" in dialog.message.text()
    fields = {
        "nik": "0000000000000000",
        "name": "TEST",
        "birth_place": "Test City",
        "birth_date": "01-01-2000",
        "address": "Synthetic Lane",
        "province": "Test Province",
        "city": "Test City",
        "district": "Test District",
        "village": "Test Village",
        "rt": "001",
    }
    for key, value in fields.items():
        dialog.inputs[key].setText(value)
    dialog.inputs["gender"].setCurrentText("Perempuan")
    dialog.address_options["rw"].setCurrentText("Not printed")
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert dialog.pages.currentIndex() == 2

    photo = tmp_path / "synthetic.png"
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not an image")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(corrupt), ""))
    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and "corrupt" in dialog.message.text())
    assert dialog.attachment is None

    Image.new("RGB", (200, 128), "blue").save(photo)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(photo), ""))
    qtbot.mouseClick(dialog.choose, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.attachment is not None)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "confirm" in dialog.message.text()
    dialog.confirm_side.setChecked(True)
    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    assert "Synthetic Lane" in dialog.review_fields.text()
    submit = repository.submit

    def database_unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("database locked")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "submit", database_unavailable)
        qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: dialog.worker is None and "retry" in dialog.message.text())
        assert dialog.pages.currentIndex() == 3
        assert "Synthetic Lane" in dialog.review_fields.text()

    qtbot.mouseClick(dialog.next, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog.worker is None and dialog.pages.currentIndex() == 4)
    assert dialog.case_id in dialog.receipt.text()
    dialog.tabs.setCurrentIndex(1)
    assert dialog.queue.item(0, 0).text() == dialog.case_id
    assert dialog.queue.item(0, 3).text() == "Pending review"
    assert len(CaseRepository(path).list_pending()) == 1
    with closing(sqlite3.connect(path)) as connection:
        form, image, sha = connection.execute(
            "SELECT form_json, image, image_sha256 FROM ktp_cases"
        ).fetchone()
    assert image == photo.read_bytes()
    assert json.loads(form)["fields"]["rt"]["value"] == "001"
    values, states = dialog._values()
    assert submit(dialog.case_id, values, states, image, sha) == dialog.case_id
    assert len(repository.list_pending()) == 1
