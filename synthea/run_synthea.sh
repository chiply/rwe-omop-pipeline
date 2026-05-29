#!/usr/bin/env bash
# Generate a synthetic patient population with Synthea v3.0.0 and export CSV.
#
# Usage: synthea/run_synthea.sh [POPULATION] [SEED]
#   POPULATION  number of living patients to generate (default 20000)
#   SEED        RNG seed for reproducibility (default 20250528)
#
# Output lands in synthea/output/csv/*.csv (one file per Synthea domain).
# The jar is downloaded on first run and is NOT committed (see .gitignore).
set -euo pipefail

POP="${1:-20000}"
SEED="${2:-20250528}"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JAR="${HERE}/synthea-with-dependencies.jar"
JAR_URL="https://github.com/synthetichealth/synthea/releases/download/v3.0.0/synthea-with-dependencies.jar"

# OpenJDK 17 is keg-only under Homebrew; make sure it is on PATH.
if [ -d /opt/homebrew/opt/openjdk@17/bin ]; then
  export PATH="/opt/homebrew/opt/openjdk@17/bin:${PATH}"
fi

if ! command -v java >/dev/null 2>&1; then
  echo "ERROR: java not found. Install a JDK 17 (e.g. 'brew install openjdk@17')." >&2
  exit 1
fi

if [ ! -f "${JAR}" ]; then
  echo "Downloading Synthea v3.0.0 jar ..."
  curl -fL -o "${JAR}" "${JAR_URL}"
fi

cd "${HERE}"
echo "Generating ${POP} patients (seed=${SEED}) ..."
java -jar "${JAR}" \
  -p "${POP}" \
  -s "${SEED}" \
  -cs "${SEED}" \
  --exporter.csv.export true \
  --exporter.csv.folder_per_run false \
  --exporter.csv.included_files "patients.csv,conditions.csv,medications.csv,encounters.csv,procedures.csv" \
  --exporter.fhir.export false \
  --exporter.hospital.fhir.export false \
  --exporter.practitioner.fhir.export false \
  --generate.only_alive_patients false \
  --exporter.years_of_history 0

echo "Done. CSVs in ${HERE}/output/csv/"
