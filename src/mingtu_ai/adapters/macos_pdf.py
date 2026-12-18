"""Read PDF text and the first page with the PDFKit that macOS includes.

The script runs in a short-lived ``osascript`` child. It reads the PDF only
from an inherited descriptor, so it needs neither Poppler nor a file path.
"""

OSASCRIPT = "/usr/bin/osascript"

# Arguments: descriptor number, output JPEG path, page limit, character limit.
# Prints one JSON object. PDFKit applies page rotation and fills the page white.
PDFKIT_SCRIPT = """
ObjC.import("AppKit");
ObjC.import("PDFKit");
function run(argv) {
  const input = $.NSFileHandle.alloc.initWithFileDescriptor(Number(argv[0]));
  const pdf = $.PDFDocument.alloc.initWithData(input.readDataToEndOfFile);
  if (pdf.isNil()) return JSON.stringify({error: "PDF is unreadable"});
  if (pdf.isLocked) return JSON.stringify({error: "PDF is password-protected"});
  const pages = Math.min(Number(pdf.pageCount), Number(argv[2]));
  if (pages < 1) return JSON.stringify({error: "PDF has no pages"});

  const limit = Number(argv[3]);
  let text = "";
  for (let index = 0; index < pages && text.length <= limit; index++) {
    const content = pdf.pageAtIndex(index).string;
    if (!content.isNil()) text += content.js + "\\n";
  }

  const image = pdf.pageAtIndex(0).thumbnailOfSizeForBox(
    $.NSMakeSize(1600, 1600), $.kPDFDisplayBoxCropBox);
  let rendered = false;
  if (!image.isNil()) {
    const bitmap = $.NSBitmapImageRep.imageRepWithData(image.TIFFRepresentation);
    if (!bitmap.isNil()) {
      const jpeg = bitmap.representationUsingTypeProperties(
        $.NSBitmapImageFileTypeJPEG, $.NSDictionary.dictionary);
      rendered = !jpeg.isNil() && jpeg.writeToFileAtomically(argv[1], false);
    }
  }
  return JSON.stringify({
    text: text.slice(0, limit), truncated: text.length > limit, rendered: rendered});
}
"""
