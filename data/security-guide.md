# Security Guide (synthetic demo document)

## Access Control
Access to production systems is granted on a least-privilege basis. Every access request must be approved by the system owner and reviewed every 90 days.

## Passwords and MFA
Passwords must be at least 14 characters long. Multi-factor authentication is mandatory for email, VPN and all cloud consoles. Hardware security keys are preferred over SMS codes.

## Laptops
Company laptops must use full-disk encryption and lock automatically after 5 minutes of inactivity. Lost or stolen laptops must be reported within 1 hour.

## Incident Reporting
Report suspected security incidents to the security team at the internal channel #sec-incidents or by calling the on-call number. Do not attempt to investigate a compromised machine yourself; disconnect it from the network and wait for instructions.

## Data Classification
Data is classified as Public, Internal, Confidential or Restricted. Restricted data, such as customer payment details, must never be stored on personal devices or shared through chat tools.
