# Orion Sync Service – Product Specification

Orion keeps configuration in sync across a customer's device fleet.

## Scale

A single tenant can register up to 50,000 devices. Above that, customers must split the fleet
across several tenants.

## Security

Data is encrypted with AES-256 at rest and TLS 1.3 in transit. Encryption keys are rotated every 90 days.

## Regions

Orion runs in two regions: EU-West and US-East. Customer data never leaves the region chosen at signup.

## Logs

Sync logs are kept for 90 days so customers can investigate configuration drift.
This is shorter than the company-wide log retention period because sync logs are high volume.
