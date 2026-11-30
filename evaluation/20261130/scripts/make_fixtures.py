"""Generate clearly synthetic documents, with no patient information."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from docx import Document

OUT = Path(__file__).resolve().parents[1] / 'fixtures'
OUT.mkdir(exist_ok=True)
TEXT = 'SYNTHETIC TEST ONLY\nResident: E2E_A001\nReport date: 2026-11-26\nVerification code: CEDAR-742\nNo real patient data.\n'
(OUT / 'resident.txt').write_text(TEXT, encoding='utf-8')
(OUT / 'monitoring.csv').write_text('resident,date,code\nE2E_A001,2026-11-26,CEDAR-742\n', encoding='utf-8')
document = Document()
document.add_heading('Synthetic resident report', 0)
for line in TEXT.splitlines():
    document.add_paragraph(line)
document.save(OUT / 'resident.docx')
# A text PDF with embedded standard Helvetica needs no download or font service.
stream = b'BT /F1 14 Tf 50 750 Td 20 TL ' + b' '.join(
    ('(' + line.replace('(', '\\(').replace(')', '\\)') + ') Tj T*').encode() for line in TEXT.splitlines()) + b' ET'
objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
           b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
           b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
           b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream']
pdf = b'%PDF-1.4\n'; offsets = [0]
for number, obj in enumerate(objects, 1):
    offsets.append(len(pdf)); pdf += f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n'
xref = len(pdf)
pdf += f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode()
pdf += b''.join(f'{offset:010} 00000 n \n'.encode() for offset in offsets[1:])
pdf += f'trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF'.encode()
(OUT / 'resident.pdf').write_bytes(pdf)
picture = Image.new('RGB', (1000, 430), 'white')
font = ImageFont.truetype('C:/Windows/Fonts/arial.ttf', 30)
ImageDraw.Draw(picture).multiline_text((40, 40), TEXT, fill='black', font=font, spacing=17)
picture.save(OUT / 'resident.png')
print('Created five synthetic fixtures')
