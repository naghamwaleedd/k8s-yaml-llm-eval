#!/usr/bin/env bash
# One IAM user per team member (rubric B4). Run once with an administrator identity.
# Usage: ./scripts/create_iam_users.sh <deployer-username> <member2> <member3> <member4>
# The first user also gets IAM write access because CloudFormation creates IAM roles.
# Temporary passwords are printed once on your terminal; pass them to members privately.
set -euo pipefail
[[ $# -ge 1 ]] || { echo "usage: $0 deployer member2 member3 member4"; exit 1; }
DEPLOYER="$1"
aws iam create-group --group-name cs489-team >/dev/null 2>&1 || true
aws iam attach-group-policy --group-name cs489-team --policy-arn arn:aws:iam::aws:policy/PowerUserAccess
aws iam attach-group-policy --group-name cs489-team --policy-arn arn:aws:iam::aws:policy/IAMReadOnlyAccess
aws iam create-group --group-name cs489-deployers >/dev/null 2>&1 || true
aws iam attach-group-policy --group-name cs489-deployers --policy-arn arn:aws:iam::aws:policy/IAMFullAccess
for u in "$@"; do
  aws iam create-user --user-name "$u" >/dev/null
  aws iam add-user-to-group --user-name "$u" --group-name cs489-team
  pw="$(openssl rand -base64 18)Aa1!"
  aws iam create-login-profile --user-name "$u" --password "$pw" --password-reset-required >/dev/null
  echo "created $u (must change password at first sign-in): $pw"
done
aws iam add-user-to-group --user-name "$DEPLOYER" --group-name cs489-deployers
echo "Enable MFA for every user in the console (IAM > Users > Security credentials)."
