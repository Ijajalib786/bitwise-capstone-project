Task: extract the details of this "<<TITLE>>" request.

<<DESCRIPTION>>

Fields that apply to every row (report once, under "shared"):
<<SHARED_FIELDS>>

Fields for each row (report one entry per row, under "records"):
<<RECORD_FIELDS>>

Rules:
- Add one record for each row the sender asks to change, in the order shown in the image. If the email names a row that is not in the image, or the image shows rows the email does not ask to change, say so in the note of that row's key field and still report the row.
- Do not add rows that were not requested. Do not merge rows.
- Copy IDs exactly as written. Do not correct or complete an ID you cannot read: report your best reading with a low confidence, or null.
- Amounts are digits with two decimals, with no currency symbol and no thousands separator.

Call report_extraction once.
