const REQUIRED_COLUMNS = [
  'utility_contact_email',
  'draft_status',
  'draft_subject',
  'draft_body',
  'draft_created_at',
  'gmail_draft_id',
];

function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu('GridScope')
    .addItem('Create Gmail Drafts', 'queueGridScopeDrafts')
    .addToUi();
}

function queueGridScopeDrafts() {
  const sheet = SpreadsheetApp.getActiveSheet();
  const values = sheet.getDataRange().getValues();

  if (values.length < 2) {
    SpreadsheetApp.getUi().alert('No queued rows were found on the active sheet.');
    return;
  }

  const headers = values[0].map((value) => String(value || '').trim());
  const headerIndex = buildHeaderIndex_(headers);
  assertRequiredColumns_(headerIndex);

  let createdCount = 0;
  let missingRecipientCount = 0;
  let skippedCount = 0;

  for (let rowOffset = 1; rowOffset < values.length; rowOffset += 1) {
    const row = values[rowOffset];
    const draftStatus = cellString_(row, headerIndex.draft_status);
    const draftId = cellString_(row, headerIndex.gmail_draft_id);

    if (draftId || draftStatus !== 'Queued') {
      skippedCount += 1;
      continue;
    }

    const recipient = cellString_(row, headerIndex.utility_contact_email);
    const subject = cellString_(row, headerIndex.draft_subject);
    const body = cellString_(row, headerIndex.draft_body);
    const sheetRowNumber = rowOffset + 1;

    if (!recipient) {
      sheet.getRange(sheetRowNumber, headerIndex.draft_status + 1).setValue('Missing Recipient');
      missingRecipientCount += 1;
      continue;
    }

    if (!subject || !body) {
      sheet.getRange(sheetRowNumber, headerIndex.draft_status + 1).setValue('Missing Draft Content');
      skippedCount += 1;
      continue;
    }

    const draft = GmailApp.createDraft(recipient, subject, body);
    sheet.getRange(sheetRowNumber, headerIndex.gmail_draft_id + 1).setValue(draft.getId());
    sheet.getRange(sheetRowNumber, headerIndex.draft_created_at + 1).setValue(new Date());
    sheet.getRange(sheetRowNumber, headerIndex.draft_status + 1).setValue('Draft Created');
    createdCount += 1;
  }

  SpreadsheetApp.getUi().alert(
    `Draft queue complete.\nCreated: ${createdCount}\nMissing recipient: ${missingRecipientCount}\nSkipped: ${skippedCount}`
  );
}

function buildHeaderIndex_(headers) {
  const index = {};
  headers.forEach((header, offset) => {
    index[String(header || '').trim()] = offset;
  });
  return index;
}

function assertRequiredColumns_(headerIndex) {
  const missing = REQUIRED_COLUMNS.filter((name) => headerIndex[name] === undefined);
  if (!missing.length) {
    return;
  }

  throw new Error(`Missing required GridScope columns: ${missing.join(', ')}`);
}

function cellString_(row, offset) {
  if (offset === undefined || offset < 0) {
    return '';
  }
  return String(row[offset] == null ? '' : row[offset]).trim();
}
