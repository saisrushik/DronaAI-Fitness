# Sample medical documents

Made-up documents for trying the medical document upload (the paperclip in the chat, or
**Profile → Health & injuries → Medical documents**). Every name, number and result in them
is invented. They are not real reports.

| File | What it is | What should happen |
|---|---|---|
| `01_blood_test_report.pdf` | A lab report with a text layer: blood sugar, lipids, blood count, vitamins, thyroid, kidney and liver | Accepted as a blood test report. Fasting glucose, HbA1c, total and LDL cholesterol and triglycerides are marked **high**; HDL and vitamin D **low**; the rest **normal**. Eating precautions: less refined sugar and saturated fat. |
| `02_knee_mri_report.pdf` | An MRI report of the left knee (partial ACL tear, meniscus tear) with the radiologist's advice | Accepted as a knee MRI report. Training precautions: no deep squats, lunges, jumping, running or pivoting for 6 weeks. **Knee** is listed as an area to protect, so a new workout plan leaves out exercises that load the knee. |
| `03_prescription.png` | A clean scan of a clinic prescription for stage 1 hypertension | Accepted. The medicine and the doctor's advice are listed as written. Eating precautions: less salt, less tea and coffee. A new workout plan is drafted in safe mode. |
| `04_thyroid_report_photo.jpg` | A phone photo of a thyroid report: tilted, uneven light, a little blurred | Accepted. TSH is marked **high** and T4 **low**; the condition it states is hypothyroidism. |
| `05_not_medical_grocery_bill.png` | A supermarket bill | Refused: "This does not look like a medical document." Nothing is stored. |
| `06_photo_without_text.jpg` | A blurred photo with nothing written on it | Refused: "No text could be read from this file." Nothing is stored. |

## Things to try

1. **Profile.** Upload `01_blood_test_report.pdf`. After about 15 seconds its analysis
   appears under Medical documents. Open **Details** to see every result with its flag.
2. **Chat.** Attach `02_knee_mri_report.pdf` with the paperclip and send. Then ask follow-ups
   without attaching it again: "what did the report say about my meniscus?", "which
   exercises should I avoid?", "what should I ask my doctor?".
3. **Translate.** Under an answer, choose a language. The answer's own language is not
   offered.
4. **Plans.** As the coach, open the customer and generate a workout plan. With the knee
   report on file, the draft has no squats, lunges or jumps, and its safety notes say why.
5. **Delete.** As the customer, delete a document from the profile. As the coach, generate
   a plan again: it is drafted without that document.

The patient on the documents is "Rahul Verma". The app does not check that a document is
about the person who uploads it.
