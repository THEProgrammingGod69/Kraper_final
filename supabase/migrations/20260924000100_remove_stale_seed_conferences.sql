-- ============================================================================
-- Kraper :: 0009 — Remove the stale seeded conferences
-- ============================================================================
-- seed.sql inserted five hardcoded rows (CVPR 2026, NeurIPS 2025, ICML 2026,
-- AAAI 2026, ICLR 2026) as a fallback for the old scraper. Every one of those
-- events has already happened, and the scraper no longer has a fallback list.
-- They are not replaced here: public.conferences is now filled only by the real
-- sources in rag_service/core/conference_scraper.py.
--
-- saved_conferences rows pointing at them are removed by the ON DELETE CASCADE
-- (none existed when this was written).
-- ============================================================================

delete from public.conferences
 where external_id like 'conf\_%' escape '\'
   and source = 'seed';
