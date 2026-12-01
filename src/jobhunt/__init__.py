"""jobHunt — direct-ATS ingestion + high-trust routing.

Two-part architecture:
  1. Direct-ATS Ingestion Engine  — poll Greenhouse/Lever/Ashby public JSON feeds,
     normalize, diff, and flag ghost/reposted roles.
  2. High-Trust Routing Layer     — pgvector candidate matching + opt-in warm-intro
     routing through a private connector graph.
"""

__version__ = "0.1.0"
