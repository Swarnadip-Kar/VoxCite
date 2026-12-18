-- Canonicalize the Courses of Study URL to the www host used by every other
-- document (both hosts serve the same PDF; citations should be consistent).
update documents
set official_url = 'https://www.iitbhilai.ac.in/index.php?pid=new_schedule_programs'
where title = 'Courses of Study'
  and official_url = 'https://iitbhilai.ac.in/index.php?pid=new_schedule_programs';
