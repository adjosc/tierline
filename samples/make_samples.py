"""Create a sample PPAP package with known problems, for demos and tests.

Run:  python samples/make_samples.py
Writes files to samples/package_bracket/.

Planted problems (the review should find all of them):
  1. Control plan is missing process step 40 (it is in the process flow).
  2. Control plan is at revision B; the drawing is at revision C.
  3. Characteristic 7 on the dimensional report is out of tolerance.
  4. One characteristic has Ppk 1.21 (below 1.33).
  5. One gage has %GRR 22% (marginal).
  6. A PFMEA line with RPN 160 has no recommended action.
  7. No material / performance test results are included.
"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

OUT = Path(__file__).parent / "package_bracket"
PART = "TL-48213-A"


def _xlsx(name: str, sheet: str, header_lines: list[list], rows: list[list]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for line in header_lines + rows:
        ws.append(line)
    wb.save(OUT / name)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    (OUT / "Drawing_TL-48213-A.txt").write_text(
        f"DESIGN RECORD\nPart Number: {PART}\nRevision: C\nDescription: Transmission mount bracket\n"
        "Material: SAE 1010 steel, 3.0 mm\nCharacteristics 1-10 ballooned.\n", encoding="utf-8")

    title = lambda t, rev="C": [[t], [f"Part Number: {PART}"], [f"Revision: {rev}"], []]

    _xlsx("Process_Flow.xlsx", "PFD", title("PROCESS FLOW DIAGRAM"), [
        ["Op", "Process step", "Type"],
        [10, "Receive coil steel", "Receiving"],
        [20, "Blank and pierce", "Stamping"],
        [30, "Form", "Stamping"],
        [40, "Weld nut", "Welding"],
        [50, "E-coat", "Outside process"],
        [60, "Final inspect and pack", "Inspection"],
    ])

    _xlsx("PFMEA.xlsx", "PFMEA", title("PROCESS FMEA"), [
        ["Op", "Function", "Failure mode", "S", "O", "D", "RPN", "Recommended action"],
        [10, "Receive steel", "Wrong material", 7, 2, 3, 42, ""],
        [20, "Pierce holes", "Hole position off", 6, 3, 4, 72, ""],
        [30, "Form flange", "Flange angle out of spec", 8, 4, 5, 160, ""],
        [40, "Weld nut", "Missing nut", 9, 2, 2, 36, "Nut presence sensor"],
        [50, "E-coat", "Thin coating", 5, 3, 4, 60, ""],
        [60, "Inspect and pack", "Mixed parts", 6, 2, 3, 36, ""],
    ])

    _xlsx("Control_Plan.xlsx", "Control Plan", title("CONTROL PLAN", rev="B"), [
        ["Op", "Characteristic", "Specification", "Method", "Sample", "Reaction plan"],
        [10, "Material cert", "SAE 1010", "Review cert", "Each coil", "Quarantine"],
        [20, "Hole position", "±0.25 mm", "CMM", "5 per shift", "Adjust die"],
        [30, "Flange angle", "90° ±1°", "Angle gage", "5 per hour", "Contain and adjust"],
        [50, "Coating thickness", "15-25 µm", "Coating gage", "1 per rack", "Contain"],
        [60, "Part ID", "Correct label", "Visual", "100%", "Relabel"],
    ])

    _xlsx("Dimensional_Results.xlsx", "Layout", title("DIMENSIONAL RESULTS"), [
        ["Char", "Description", "Nominal", "LSL", "USL", "Measured", "OK/NG"],
        [1, "Overall length", 120.0, 119.5, 120.5, 120.1, "OK"],
        [2, "Overall width", 45.0, 44.7, 45.3, 45.05, "OK"],
        [3, "Hole 1 dia", 8.5, 8.4, 8.6, 8.52, "OK"],
        [4, "Hole 2 dia", 8.5, 8.4, 8.6, 8.49, "OK"],
        [5, "Hole spacing", 60.0, 59.75, 60.25, 60.1, "OK"],
        [6, "Flange height", 22.0, 21.7, 22.3, 22.1, "OK"],
        [7, "Flange angle", 90.0, 89.0, 91.0, 91.4, "OK"],
        [8, "Nut torque-out", 25.0, 20.0, 40.0, 31.0, "OK"],
    ])

    _xlsx("Capability_Study.xlsx", "Initial process study", title("INITIAL PROCESS STUDY"), [
        ["Characteristic", "n", "Mean", "Std dev", "Ppk"],
        ["Hole spacing", 100, 60.02, 0.035, 2.19],
        ["Flange angle", 100, 90.35, 0.18, 1.21],
        ["Flange height", 100, 22.05, 0.04, 2.08],
    ])

    _xlsx("MSA_GageRR.xlsx", "Gage R&R", title("MEASUREMENT SYSTEM ANALYSIS"), [
        ["Gage", "Characteristic", "%GRR", "ndc"],
        ["CMM-02", "Hole spacing", 6.1, 14],
        ["AG-117 angle gage", "Flange angle", 22.0, 6],
    ])

    (OUT / "PSW.txt").write_text(
        f"PART SUBMISSION WARRANT\nPart Number: {PART}\nRevision: C\nCustomer: Example OEM\n"
        "Submission level: 3\nReason: Initial submission\nIMDS ID: 123456789\n"
        "Declaration: [to be signed after review]\n", encoding="utf-8")

    (OUT / "Customer_Specific_Requirements.txt").write_text(
        "CUSTOMER-SPECIFIC REQUIREMENTS RECORD\n"
        f"Part Number: {PART}\nRevision: C\nPackaging approval: pack spec PS-221 approved\n"
        "Run at rate: completed, 1,200 parts in 8 hours\n", encoding="utf-8")

    print(f"Sample package written to {OUT}")


if __name__ == "__main__":
    main()
