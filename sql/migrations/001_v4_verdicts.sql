-- Prompt v4 (12 Nov 2026): each verdict also has a confidence (from v3), the reference
-- section it relied on, and whether that section was one the assessor was shown (in force
-- on the date of sale). Safe to run more than once. Fresh databases get these from schema.sql.
ALTER TABLE assessments
    ADD COLUMN IF NOT EXISTS confidence        int,
    ADD COLUMN IF NOT EXISTS citation          text,
    ADD COLUMN IF NOT EXISTS citation_verified boolean;
