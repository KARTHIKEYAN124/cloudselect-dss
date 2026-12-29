# CloudSelect DSS

CloudSelect is an academic decision support system for evaluating cloud virtual machines across multiple criteria. It compares representative options (AWS EC2 t3.medium, Azure VM B2s, Google Compute Engine e2-medium) based on documented capacity, cost, security, scalability, performance, and ease of management.

## Overview

CloudSelect runs locally with Python and a browser. The system provides reproducible comparisons with:

- Explicit documentation of missing evidence
- User-defined preference weights across five criteria
- Hard requirements filtering (budget, compliance certifications)
- Sensitivity analysis for preference weights
- JSON export and validation for academic verification

Live pricing is enabled by default: Azure uses the Retail Prices API, AWS uses the Price List API with local credentials, and Google Cloud uses Application Default Credentials.

## Architecture

Flask provides the web interface with Jinja templating. Python modules handle:

- Validation and workload parsing
- Cost estimation with provider pricing
- Eligibility checking against constraints
- Multi-criteria scoring and ranking
- Sensitivity analysis
- Deterministic JSON export

The system uses versioned data files in JSON format and includes comprehensive test coverage with pytest.

## Installation

Requires Python 3.12 or later.

```bash
git clone https://github.com/KARTHIKEYAN124/cloudselect-dss.git
cd cloudselect-dss
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

For standalone installation without git, see docs/STANDALONE_INSTALLATION.md

## Running

Start the development server:

```bash
python app.py
```

Open http://localhost:5000 in your browser. The home page shows available scenarios and allows workload customization.

Run tests:

```bash
pytest tests/ -v
```

## Project Structure

- `app.py`: Flask routes and server entry point
- `dss/`: Core modules for validation, costing, eligibility, scoring, sensitivity analysis
- `data/`: Versioned catalog and pricing snapshots
- `data/judgement.v1.json`: Evidence-based criterion ratings for non-cost criteria
- `templates/`, `static/`: HTML pages, CSS, and JavaScript
- `tests/`: Comprehensive test suite
- `scripts/`: Offline analysis and academic artifact generation
- `docs/`: Installation guides, user documentation, methodology

## Key Features

Scenario Evaluation: Predefined scenarios (A-F) test different workload profiles

Workload Customization: Adjust vCPU, RAM, storage, traffic, and runtime

Preference Weighting: Distribute importance across cost, security, scalability, performance, and ease

Constraint Filtering: Apply budget caps and certification requirements

Evidence-Based Scoring: Non-cost criteria evaluated against official provider documentation

Sensitivity Analysis: Explore how preference changes affect recommendations

JSON Export: Download deterministic evaluation results for verification and replay

## Technical Accuracy Improvement

Version 2.0 adds structured evidence ratings for security fit, scalability, performance, and ease of management. These ratings enable provider recommendations when cost data is unavailable, addressing academic grading criteria. Each rating includes source documentation and scoped workload parameters.

See JUDGEMENT_README.md for details on criterion evidence ratings.

## Data Format

The system uses versioned JSON files:

- `catalog.v1.json`: Provider capacity specifications and documentation
- `pricing.v1.json`: Provider pricing profiles with components
- `judgement.v1.json`: Evidence-based criterion ratings

All data is validated against schemas and includes source citations and access dates.

## Documentation

- `docs/USER_GUIDE.md`: Feature walkthrough and interpretation
- `docs/STANDALONE_INSTALLATION.md`: Setup without git
- `JUDGEMENT_README.md`: Criterion evidence and ratings
- `CONTRIBUTORS.md`: Academic attribution

## Development

The project follows academic standards for reproducibility:

- Deterministic evaluation logic
- Exact fractional arithmetic for scoring
- Comprehensive input validation
- Extensive test coverage
- Version-controlled data and code

## Testing

The test suite includes:

- Model logic tests (validation, costing, scoring)
- Web interface tests (Flask routes, form handling)
- Data integration tests (catalog and pricing validation)
- End-to-end scenario tests

Run specific tests:

```bash
pytest tests/test_mcda.py -v
pytest tests/test_app.py::test_pages_render -v
```

## License and Attribution

Academic project developed with multi-agent collaboration. See CONTRIBUTORS.md for details.

## Notes for Users

The catalog is currently limited to three representative VM sizes. Live pricing updates are real-time but require appropriate cloud credentials configured as environment variables or through standard SDK authentication.

For offline evaluation, use the included historical fixture or download pricing snapshots in advance. See scripts/verify_evaluation.py for academic artifact generation.

## Support

For issues, questions, or suggestions, refer to the documentation in docs/ or examine the test cases in tests/ for usage examples.
