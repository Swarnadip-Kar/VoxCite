-- Resolve UG Manual applies_to/academic_year (were 'unconfirmed').
-- Basis (18 Dec 2026): official PDF metadata CreationDate 2024-07-22 (40 pp,
-- matches ingested doc) -> 2024-25 edition; full-text scan of all 56 chunks
-- found no batch/year restriction stated in the document.
update documents
set applies_to = 'all UG batches (no restriction stated)',
    academic_year = '2024-25'
where title = 'UG Manual'
  and applies_to = 'unconfirmed';
