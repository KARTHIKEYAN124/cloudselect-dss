# Technical Accuracy Ratings (judgement.v1.json)

This file contains evidence-based ratings for the four non-cost criteria across the three provider options (AWS t3.medium, Azure B2s, Google e2-medium).

## Purpose

The DSS tool originally could only score cost estimates, leaving the other four criteria (security, scalability, performance, and ease of management) unknown. This made recommendations impossible in cost-agnostic scenarios, affecting the Technical Accuracy portion of the grade.

The judgement.v1.json file provides structured evidence ratings based on official provider documentation for the reference workload:
- **Workload**: 2 vCPU, 4 GiB RAM, 100 GiB storage, 200 GiB outbound traffic, 730 hours monthly
- **Region**: Western Europe (AWS: eu-west-1, Azure: westeurope, Google: europe-west1)

## Scoring

Each criterion is scored 1-5:
- **Score = 1 + number of met checks** (out of 4 checks per criterion)
- **1** = no checks met (minimum viable)
- **5** = all 4 checks met (optimal)

Each check has observable evidence (met/unmet) with authoritative source links.

## Results

### Scenario D (Startup, 2 vCPU)
- **AWS t3.medium**: Confirmed recommendation (4.50)
  - Security: 4/5 (no EBS encryption by default)
  - Scalability: 5/5 (all checks met)
  - Performance: 4/5 (sustained CPU below 80% threshold)
  - Ease: 4/5 (memory monitoring requires agent)

- **Azure B2s**: Provisional (3 ratings available)
  - Security: 5/5
  - Scalability: 4/5 (retirement announced for 2028)
  - Performance: 2/5 (low sustained CPU, no network bandwidth, low IOPS)
  - Ease: 5/5

- **Google e2-medium**: Provisional
  - Security: 3/5 (default network allows SSH)
  - Scalability: 5/5
  - Performance: 5/5
  - Ease: 5/5

## Usage

The ratings are automatically applied when evaluating scenarios. Run the tool with Scenario D to see AWS recommended with a combined score.

## Verification

Each rating entry includes:
- **met**: boolean (true/false)
- **scope**: exact workload parameters matching the evaluation context
- **source**: official provider documentation with HTTPS link and access date

Team review is recommended before treating these as final verdicts, especially for scenarios with close scores (< 0.10 points apart).
