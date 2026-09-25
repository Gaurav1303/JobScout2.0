import pytest

from jobscout.profile.parse import ResumeError, read_resume, resume_text

from .docgen import write_docx, write_pdf


def test_every_golden_resume_reads_back_from_its_file_format(golden, tmp_path):
    path = golden.write(tmp_path)
    text, digest = read_resume(path)
    assert len(digest) == 64
    assert golden.expected["name"] in text
    for line in golden.text.splitlines()[:6]:
        if line.strip():
            assert " ".join(line.split()) in text


def test_pdf_with_several_pages(tmp_path):
    body = "\n".join(f"Line {i} of a long resume" for i in range(120))
    text, _ = read_resume(write_pdf(tmp_path / "long.pdf", body))
    assert "Line 0 of a long resume" in text and "Line 119 of a long resume" in text


def test_docx_tables_are_read(tmp_path):
    import docx

    document = docx.Document()
    document.add_paragraph("Sam Doe - Accountant with a table of skills below")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "IFRS"
    table.rows[0].cells[1].text = "Xero"
    path = tmp_path / "t.docx"
    document.save(str(path))
    assert "IFRS | Xero" in read_resume(path)[0]


def test_unsupported_format():
    with pytest.raises(ResumeError, match="unsupported resume format"):
        resume_text(b"hello", "resume.pages")


def test_empty_or_scanned_pdf_is_explained(tmp_path):
    path = write_pdf(tmp_path / "scan.pdf", "")
    with pytest.raises(ResumeError, match="scanned PDF"):
        read_resume(path)


def test_corrupt_files_raise_resume_errors():
    with pytest.raises(ResumeError):
        resume_text(b"%PDF-1.4 garbage", "x.pdf")
    with pytest.raises(ResumeError):
        resume_text(b"not a zip", "x.docx")


def test_docx_round_trip(tmp_path):
    text, _ = read_resume(write_docx(tmp_path / "r.docx", "Alex Kim\nNurse practitioner with ten years in family medicine"))
    assert text == "Alex Kim\nNurse practitioner with ten years in family medicine"
