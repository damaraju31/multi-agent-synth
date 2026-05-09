## Initial Outage and Scope

# Initial Outage and Scope

The outage occurred on July 19, 2024, with millions of Windows systems failing and showing the infamous Blue Screen of Death (BSOD). At 04:09 UTC, as part of regular operations, CrowdStrike released a content configuration update for the Windows sensor to gather telemetry on possible novel threat techniques. The problematic Rapid Response Content configuration update resulted in a Windows system crash.

On 19 July 2024, the American cybersecurity company CrowdStrike distributed a faulty update to its Falcon Sensor security software that caused widespread problems with Microsoft Windows computers running the software. As a result, roughly 8.5 million systems crashed and were unable to properly restart, in what has been called the largest outage in the history of information technology.

Multiple BSOD events were recorded across various hosts throughout the day, with differing stop codes and faulting modules. One of the earliest recorded events occurred at 05:00 UTC on host `host_jkl012`, with stop code `0xDEADDEAD` and faulting module `win32k.sys`. Another event was recorded at 06:55 UTC on host `host_stu901`, with stop code `0x0000003B` and faulting module `csagent.sys`. Further crashes continued into the morning, including an event at 07:51 UTC on host `host_pqr678`, with stop code `0x0000007E` and faulting module `win32k.sys`.

Systems in scope included Windows hosts running sensor version 7.11 and above that were online between 04:09 UTC and 05:27 UTC and received the update. Mac and Linux hosts were not impacted.

By 09:45 UTC, CrowdStrike CEO George Kurtz confirmed that the fix was deployed and that the problem was not the result of a cyberattack. The issue involved a Rapid Response Content update with an undetected error.

The outage disrupted daily life, businesses, and governments around the world, with many industries affected — including airlines, airports, banks, hotels, hospitals, manufacturing, stock markets, broadcasting, gas stations, retail stores, and governmental services such as emergency services and websites. Because this process needed to be done locally on each individual machine, recovery was "expected to take days" for affected businesses, with technical staff needing to reboot affected computers individually with manual intervention on each system.

## Software Flaw Leading to Out-of-Bounds Memory Read

## Software Flaw Leading to Out-of-Bounds Memory Read

At the time of the incident, the sensor code for the IPC Template Type described 20 different input sources for use by the Template Instance — meaning that when the sensor wanted to make a detection decision based on the IPC Template Type, the sensor code would supply 20 different input sources to the Content Interpreter. However, the definition of the IPC Template Type in the Template Type Definitions file stated that it expected 21 input fields, and this definition resulted in Template Instances in Channel File 291 that expected to operate on 21 inputs. This mismatch was not detected during development of the IPC Template Type, and the test cases and Rapid Response Content used to test it did not trigger a fault during feature development or during testing of the sensor 7.11 release.

The Falcon sensor's rules engine was designed to receive a specific number of inputs and take corresponding actions based upon configurations, with each input leading to a specific threat detection action defined by the rules. One of the configurations sent on July 19, 2024, contained an extra input for which there was no defined action, and this mismatch led the software to follow a configuration without knowing which rules to follow, triggering a malfunction.

Due to a bug in the Content Validator, one of the two Template Instances deployed that day passed validation despite containing problematic content data. The Content Validator-tested Template Instance did not observe that the mismatched number of inputs would cause a system crash when provided to the Content Interpreter by the IPC Template Type.

The Content Interpreter was evaluated against a comparison for the 21st input value, but it expected only 20 values. Therefore, the attempt to access the 21st value produced an out-of-bounds memory read beyond the end of the input data array and resulted in a system crash. Once Rapid Response Content was delivered that used a non-wildcard matching criterion for the 21st input, the Content Interpreter performed an out-of-bounds read of the input array — an issue that is not an arbitrary memory write and has been independently reviewed.

After reading an invalid pointer into register r8, the control flow performs a NULL pointer check and then attempts a read through the invalid pointer, resulting in an out-of-bounds read and a subsequent bugcheck. When received by the sensor and loaded into the Content Interpreter, the problematic content in Channel File 291 resulted in an out-of-bounds memory read triggering an exception that could not be gracefully handled, resulting in a Windows operating system crash (BSOD).

Falcon hooks into the Microsoft Windows OS as a Windows kernel process with high privileges, giving it the ability to monitor operations in real time across the OS. The `csagent.sys` module is registered as a file system filter driver commonly used by anti-malware agents to receive notifications about file operations such as the creation or modification of a file — often used by security products to scan any new file saved to disk. The root cause is specifically identified as a memory safety issue: a read out-of-bounds access violation in the CSagent driver.

Opening a crash dump in the Windows kernel debugger and using the standard `!analyze -v` command reveals that a memory fault (also known as an "access violation") bugcheck has occurred. The bugcheck is of type `PAGE_FAULT_IN_NONPAGED_AREA`, indicating that invalid system memory was referenced — an error that cannot be protected by try-except, as the address is either plain bad or pointing at freed memory. Observations from crash dump analysis confirm CrowdStrike's own finding that this was a read-out-of-bounds memory safety error in the CrowdStrike-developed `csagent.sys` driver.

## Impact Across Industries and Geographies

## Impact Across Industries and Geographies

The 2024 CrowdStrike outage was sweeping in its reach, touching virtually every corner of the global economy and disrupting critical services across dozens of countries.

### Aviation

The outage disrupted daily life, businesses, and governments around the world, with airlines, airports, banks, hotels, hospitals, manufacturing, stock markets, broadcasting, gas stations, retail stores, and governmental services among the many industries affected. The outage grounded thousands of flights worldwide, leading to significant delays and cancellations of more than 10,000 flights around the world. Globally, 5,078 air flights — 4.6% of those scheduled that day — were cancelled. In the United States, affected airlines included Delta, United, and American Airlines, which were forced to cancel hundreds of flights until systems were restored.

In Asia, the disruptions were equally severe. In India, the outage affected IndiGo Airlines, Akasa Air, SpiceJet, and Vistara, with handwritten boarding passes issued throughout the outage; the Ministry of Civil Aviation ordered airlines and airports to be compassionate and provide food and seating to waiting customers as needed. At 18:14 IST, over 200 Indian flights had been cancelled, with IndiGo alone cancelling 192. In India, the Reserve Bank of India said that only 10 banks and NBFCs were affected by the outage, as few banks use CrowdStrike tools and many banks' critical systems do not run on the cloud; NSE, BSE, and India's largest bank, State Bank of India, said they were unaffected.

### Banking and Financial Services

Online banking systems and financial institutions around the world were affected by the outage, with multiple payment platforms directly impacted and some individuals not receiving their paychecks when expected. The apps of Australian banks NAB, Westpac, ANZ, Commonwealth Bank, Bendigo Bank, and Suncorp were affected. Polish banks, including Santander Bank Polska, ING Bank Śląski, and mBank, encountered issues related to the outage; Santander BP's helpline, video, and chat services were affected, while PKO Bank Polski clarified that its iPKO and IKO services were stable.

### Government and Emergency Services

The United States Department of Homeland Security, NASA, Federal Trade Commission, National Nuclear Security Administration, Department of Justice, and Department of Education were affected, and the Department of the Treasury and Department of State reported minor disruptions; the Department of Veterans Affairs and Department of Energy also experienced disruptions.

In the United States, there were outages in 911 service or disruptions in 911 call centres' operation in some parts of Alaska, Arizona, Florida, Iowa, Indiana, Kansas, Maryland, Michigan, Minnesota, New York, Ohio, Oregon, Pennsylvania, and Virginia, with 911 down for all of New Hampshire. New Hampshire's 911 system was later restored after an overnight outage.

### Healthcare

Many hospitals across North America paused non-urgent surgeries and visits; some affected hospitals had limited or no access to patient records, and in the United States, Memorial Sloan Kettering Cancer Center postponed all procedures requiring anaesthesia, while the Mass General Brigham hospital system cancelled all non-emergency procedures and medical visits.

### Retail, Media, and Other Services

Self-checkout and online order systems at some Australian retailers and fast food chains were out of service. The mobile application of the Starbucks coffee chain was limited to basic viewing of accounts made before the update, with ordering limited to in-store purchases only.

Many video screens in New York City's Times Square turned off.

### The 2024 Summer Olympics

The operations of the 2024 Summer Olympics, scheduled to start the following week in Paris, France, were also affected. The outage occurred a day after the Olympic Village opened and organisers were processing the arrivals of athletes and delegates. The organising committee said that a contingency plan was activated and that only the delivery of uniforms and accreditations were affected, while the accreditation desk at the press centre was closed and security checks were done manually using a list of names.

## Restoration Efforts and System Stabilisation

## Restoration Efforts and System Stabilisation

Following the widespread disruption caused by the faulty CrowdStrike update, response efforts moved quickly. CrowdStrike confirmed it was actively working with impacted customers, that Mac and Linux hosts were not affected, that the incident was not a security attack, and that the issue had been identified, isolated, and a fix deployed.

On 19 July 2024 at 04:09 UTC, CrowdStrike had distributed a faulty configuration update for its Falcon sensor software running on Windows PCs and servers. A modification to Channel File 291, responsible for screening named pipes, caused an out-of-bounds memory read in the Windows sensor client, resulting in an invalid page fault. The update caused machines to either enter a bootloop or boot into recovery mode. CrowdStrike reverted the content update at 05:27 UTC, and devices that booted after the revert were not affected.

Despite the swift reversion, recovery for affected organisations proved to be a significant undertaking. IT administrators had to manually boot affected systems into Safe Mode or the Windows Recovery Environment to delete the problematic Channel File 291 and restore normal operations — a process that was labour-intensive, especially for organisations with many affected devices, and in some cases required physical access to each machine. As one industry source noted, technical staff would need to go and reboot each and every computer affected, which could be a monumental task.

Complications were further compounded for some organisations by their use of disk encryption. On devices with Windows' BitLocker disk encryption enabled — commonly used by corporations to increase security — the problem was exacerbated because the 48-digit numeric BitLocker recovery keys, unique to each system, required manual input, with additional challenges supplying keys to remote users. Several organisations utilising local servers for BitLocker key storage could not access keys stored on servers that had themselves crashed.

To assist with recovery, both Microsoft and CrowdStrike deployed a range of tools and resources. Microsoft released a recovery tool that uses a USB drive to boot and repair affected systems. CrowdStrike provided an instructional video to guide users through a self-remediation process, as well as an update to their initial remediation that accelerated recovery of impacted systems, encouraging customers to follow the Tech Alerts for the latest updates. CrowdStrike began working with customers and partners to bring systems online as quickly as possible, initially through manual remediation — efforts that enabled systems to come back online within hours — before introducing automated techniques on July 22, 2024, to further accelerate the process.

These efforts ultimately proved effective. As of July 29 at 5 p.m. PT, approximately 99% of Windows sensors were back online compared to before the content update, with CrowdStrike noting a typical week-over-week variance of around 1% in sensor connections. As of July 29, virtually all customer systems were back up and running.

## Strengthening Validation, Testing, and Deployment Processes

## Strengthening Validation, Testing, and Deployment Processes

In the wake of the July 19 incident, CrowdStrike has moved swiftly to implement a comprehensive set of measures spanning runtime safeguards, validation logic, testing rigor, and deployment strategy — all designed to prevent a recurrence.

### Runtime Bounds Checking and Hotfix Releases

Bounds checking was added to the Content Interpreter function that retrieves input strings on July 25, 2024, along with an additional check that the size of the input array matches the number of inputs expected by the Rapid Response Content. [^M1::p3::seg1] This added bounds check prevents the Content Interpreter from performing an out-of-bounds access of the input array and crashing the system. [^M1::p4::seg0] These fixes are being backported to all Windows sensor versions 7.11 and above through a sensor software hotfix release, which will be generally available by August 9, 2024. [^M1::p4::seg0]

### Strengthening the Content Validator

The Content Validator checks the validity of channel files against their definition in the Template Type Definitions file. [^M1::p7::seg1] However, the Content Validator-tested Template Instance did not observe that the mismatched number of inputs would cause a system crash when provided to the Content Interpreter by the IPC Template Type. [^M1::p5::seg1] To address this, the Content Validator is being modified to add new checks to ensure that content in Template Instances does not include matching criteria that match over more fields than are being provided as input to the Content Interpreter. [^M1::p5::seg0] This fix will be released to production by August 19, 2024. [^M1::p5::seg0] Additionally, the Content Validator was modified to only allow wildcard matching criteria in the 21st field, which prevents the out-of-bounds access in the sensors that only provide 20 inputs. [^M1::p5::seg0]

### Expanded Testing Coverage

Newly released Template Types are stress tested across many aspects, such as resource utilization, system performance impact, and detection volume. For many Template Types, including the IPC Template Type, a specific Template Instance is used to stress test the Template Type by matching against any possible value of the associated data fields to identify adverse system interactions. [^M1::p5::seg0] To further improve coverage, automated tests have been created that test with non-wildcard matching criteria for each field, confirming that all fields in each Template Type are validated. This step has been done for all existing Template Types and is required for all future Template Types. [^M1::p4::seg1] Additionally, all future Template Types include test cases with additional scenarios that better reflect production usage. [^M1::p5::seg0]

The Content Configuration System has also been updated with new test procedures to ensure that every new Template Instance is tested, regardless of the fact that the initial Template Instance is tested with the Template Type at creation, providing Template Instances with additional testing prior to production deployment. [^M1::p6::seg0]

### Phased Deployment and Customer Control

Staged deployment mitigates impact if a new Template Instance causes failures such as system crashes, false-positive detection volume spikes, or performance issues. New Template Instances that have passed canary testing are to be successively promoted to wider deployment rings or rolled back if problems are detected. Each ring is designed to identify and mitigate potential issues before wider deployment, and promoting a Template Instance to the next successive ring is followed by additional bake-in time, where telemetry is gathered to determine the overall impact of the Template Instance on the endpoint. [^M1::p6::seg0] This reflects a new "system of concentric rings" approach for rolling out updates. [^M8::seg2]

The Falcon platform has also been updated to provide customers with increased control over the delivery of Rapid Response Content, allowing customers to choose where and when Rapid Response Content updates are deployed. [^M1::p6::seg0] Customers can now choose their level of update adoption: early adopter, general availability, or opt-out/delay. [^M8::seg2]

### Independent Third-Party Review

CrowdStrike has engaged two independent third-party software security vendors to conduct further review of the Falcon sensor code for both security and quality assurance, and is additionally conducting an independent review of the end-to-end quality process from development through deployment. Both vendors have started reviews with an immediate focus on the July 19 impacted code and process. [^M1::p6::seg1] Since the incident, CrowdStrike has endeavored to be transparent and has undertaken a full review of its systems, beginning to implement plans to bolster content update procedures so that it emerges from the experience as a stronger company. [^M3::p1::seg1]

## Lessons Learned and the Future of Endpoint Security

## Lessons Learned and the Future of Endpoint Security

The CrowdStrike outage of July 2024 exposed deep structural vulnerabilities in the way modern enterprises depend on security software — and prompted urgent questions about platform design, kernel-level access, redundancy, and the opportunistic threat actors who exploit moments of chaos.

### The Monoculture Problem

Windows is an open and flexible platform used by many of the world's top businesses for high availability use cases where security and availability are non-negotiable. Yet that very dominance carries systemic risk. The outage raised questions about oligopoly and centralisation in the information technology sector, as the majority of the world's computers use Microsoft Windows, creating a monoculture that reduces resiliency. As one expert put it starkly, cybersecurity expert Ciaran Martin said, "This is a very, very uncomfortable illustration of the fragility of the world's core internet infrastructure." The interconnected nature of security tooling compounds the problem: critical infrastructure expert Gregory Falco observed that "cybersecurity providers are part of this homogenous backbone of modern systems and are so core to how we operate that a glitch in their operations will have similar impacts to failures in systems that are household names."

### The Double-Edged Sword of Kernel-Level Security

A central technical debate emerging from the incident concerns the role of kernel-mode drivers in security products. Many security vendors such as CrowdStrike and Microsoft leverage a kernel driver architecture. Kernel drivers allow for system-wide visibility, and the capability to load in early boot to detect threats like boot kits and root kits which can load before user-mode applications. Kernel drivers are also often utilized by security vendors for potential performance benefits — for example, analysis or data collection for high throughput network activity may benefit from a kernel driver.

Beyond visibility and performance, a second benefit of loading into kernel mode is tamper resistance. Security products want to ensure that their software cannot be disabled by malware, targeted attacks, or malicious insiders, even when those attackers have admin-level privileges. They also want to ensure that their drivers load as early as possible so that they can observe system events at the earliest possible time. Windows provides a mechanism to launch drivers marked as Early Launch Antimalware (ELAM) early in the boot process for this reason, and CrowdStrike signs its CSboot driver as ELAM, enabling it to load early in the boot sequence.

However, these benefits come with a critical tradeoff. There is a tradeoff that security vendors must rationalize when it comes to kernel drivers. Kernel drivers provide visibility and tamper resistance at the cost of resilience. Since kernel drivers run at the most trusted level of Windows, where containment and recovery capabilities are by nature constrained, security vendors must carefully balance needs like visibility and tamper resistance with the risk of operating within kernel mode.

In the CrowdStrike case, that risk materialized directly: CrowdStrike described the root cause as a memory safety issue — specifically a read out-of-bounds access violation in the CSagent driver. Any reliability problem like this invalid memory access issue can lead to widespread availability issues when not combined with safe deployment practices.

### The Need for Redundancy and Better Deployment Practices

The incident made clear that resilience requires more than good code — it requires deliberate architecture. Security experts suggested more redundancy to avoid single points of failure, wider use of decentralised and heterogeneous federated systems, and pointed to public anger at the failure of political leaders to regulate for diversity and competition. In an interview with *Wired*, cybersecurity consultant Jake Williams said that this outage has "shown why pushing updates without IT intervention is unsustainable," and that "people may now demand changes in this operating model."

Experts speculated that the update was not put through routine patch management procedures — such as testing the update in a sandbox — to verify there were no problems. While it has been a best practice for years to allow automated updates to ensure systems are always up to date, the CrowdStrike issue laid bare the underlying risk with that approach. For mission-critical systems, testing updates before deployment or having some form of staging environment before pushing updates to production might help to mitigate some risk.

Manual workarounds also ensure critical business processes can continue even when technology fails. This approach was common before the digital age and, in the event of an outage, can serve as a fallback.

### The Resilience of CrowdStrike's Platform — and the Road to Recovery

Despite the severity of the incident, CrowdStrike's core mission remains intact. CrowdStrike has defined itself through the world's most advanced cloud-native platform that protects and enables the people, processes, and technologies that drive modern enterprise, securing the most critical areas of risk — endpoints and cloud workloads, identity, and data — to keep customers ahead of today's adversaries and stop breaches. Recovery from the outage itself was swift: CrowdStrike acknowledged the incredible round-the-clock efforts of customers and partners who mobilized immediately to restore systems, and as of July 29, 2024, approximately 99% of Windows sensors were back online.

### Opportunistic Threat Actors and the Imperative of Vigilance

The chaos of a major outage does not go unnoticed by malicious actors. Governments worldwide and cybersecurity agencies warned of digital phishing scams after the incident, with cyber criminals sending phishing emails purporting to be CrowdStrike support and impersonating CrowdStrike staff in phone calls shortly afterward. CrowdStrike itself documented the breadth of this exploitation: the security vendor received reports of phishing emails sent to customers posing as CrowdStrike support, fake phone calls impersonating CrowdStrike staff, scripts being sold claiming to automate recovery from the botched update, and actors posing as independent researchers claiming the outage was due to a cyberattack and offering remediation insights.

In response, authorities were unequivocal. CISA urged individuals and organizations to only follow instructions from legitimate sources and to avoid opening suspicious emails and links. CISA observed threat actors taking advantage of this incident for phishing and other malicious activity, and urged organizations and individuals to remain vigilant and only follow instructions from legitimate sources.

The July 2024 outage thus served as a multifaceted lesson: that the architecture of security software carries its own risks, that monocultures amplify failures, that deployment discipline is non-negotiable — and that in any moment of widespread disruption, the threat landscape expands rather than contracts.

## Disputed Claims

- **The file's delivery status is reported as either delivered or rolled back.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0004] [^L1::evt_0007] [^L1::evt_0013] [^L1::evt_0016] [^L1::evt_0019] [^L1::evt_0022] [^L1::evt_0025] [^L1::evt_0028] [^L1::evt_0031] [^L1::evt_0037] [^L1::evt_0040] [^L1::evt_0043] [^L1::evt_0049]

- **The sensor version is variously reported as 7.09.0, 7.10.0, 7.11.0, 7.11.1, or 7.11 and above.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0039] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051] [^M1::p1::seg1] [^M7::seg0]

- **The sensor status is reported to be crashed, running, or rolled back, with conflicting information among the claims.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0027] [^L1::evt_0042] [^L1::evt_0051]

- **Multiple faulting modules are reported for the BSOD event, including win32k.sys, ntoskrnl.exe, and csagent.sys, and a minidump path is identified.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0005] [^L1::evt_0008] [^L1::evt_0011] [^L1::evt_0014] [^L1::evt_0017] [^L1::evt_0020] [^L1::evt_0023] [^L1::evt_0026] [^L1::evt_0029] [^L1::evt_0032] [^L1::evt_0035] [^L1::evt_0038] [^L1::evt_0041] [^L1::evt_0044] [^L1::evt_0047] [^L1::evt_0050]

- **CrowdStrike's cloud-native Falcon platform uses AI, machine learning, and threat intelligence to protect customer systems and is widely used.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p1::seg0] [^M2::p1::seg0] [^M3::p3::seg0] [^M6::seg0] [^M6::seg1] [^M6::seg54] [^M8::seg0]

- **Rapid Response Content comprises multiple Template Instances, which are instantiations of specific Template Types, delivered and updated via these instances.**
  Rationale: The claim states that Rapid Response Content (RRC) comprises multiple Template Instances, which are instantiations of specific Template Types, and are delivered and updated via these instances. Chunk M1::p7::seg0 explicitly states, "Rapid Response Content: Consists of multiple Template Instances bundled together." It further defines "Template Instances" as "Matching criteria developed by detection engineers. Template Instances consist of regex content intended for use with a specific Template Type." Chunk M7::seg2 corroborates this by stating, "Rapid Response Content is delivered as 'Template Instances,' which are instantiations of a given Template Type." Regarding delivery and updates, M7::seg2 mentions, "The Content Configuration System is used to create Template Instances, which are validated and deployed to the sensor through a mechanism called Channel Files," and M1::p5::seg1 confirms updates, stating, "a Template Instance was released to production as part of a Rapid Response Content update." [NLI override: contradiction prob=1.00 on chunks M1::p7::seg0 vs M7::seg2]
  Sources: [^M1::p1::seg1] [^M1::p5::seg1] [^M1::p7::seg0] [^M7::seg2]

- **The IPC Template Type's sensor code provides either 20 or 21 inputs, conflicting with the expected 20 or defined 21 inputs.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p3::seg0] [^M1::p4::seg0] [^M2::p1::seg1] [^M8::seg2]

- **Template Types represent a sensor capability, enabling new telemetry and detection, with parameters defined in a Template Type Definitions file and configured dynamically by Template Instances.**
  Rationale: The claim is directly supported by the provided evidence. Chunk M7::seg2 explicitly states that "Template Types represent a sensor capability that enables new telemetry and detection, and their runtime behavior is configured dynamically by the Template Instance." Chunk M1::p7::seg0 further specifies that the "Template Type Definitions file: Defines the parameters of each Template Type" and that "Template Instances are defined using a UI driven by the Template Type Definitions file." [NLI override: contradiction prob=1.00 on chunks M1::p7::seg0 vs M7::seg2]
  Sources: [^M1::p7::seg0] [^M7::seg2]

- **CrowdStrike's cloud-native Falcon platform uses AI, machine learning, and threat intelligence to protect customer systems and is widely used.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p1::seg0] [^M2::p1::seg0] [^M3::p3::seg0] [^M6::seg0] [^M6::seg1] [^M6::seg54] [^M8::seg0]

- **The falcon sensor's status is reported as running, crashed, or rolled back across multiple event timestamps.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0039] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051] [^M3::p3::seg0]

- **Multiple distinct event IDs are provided for the event.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0003] [^L1::evt_0004] [^L1::evt_0005] [^L1::evt_0006] [^L1::evt_0007] [^L1::evt_0009] [^L1::evt_0011] [^L1::evt_0012] [^L1::evt_0013] [^L1::evt_0015] [^L1::evt_0016] [^L1::evt_0017] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0025] [^L1::evt_0026] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0031] [^L1::evt_0032] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0037] [^L1::evt_0038] [^L1::evt_0039] [^L1::evt_0040] [^L1::evt_0041] [^L1::evt_0042] [^L1::evt_0043] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051]

- **Multiple distinct host IDs are associated with the event in the claims.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0003] [^L1::evt_0004] [^L1::evt_0005] [^L1::evt_0006] [^L1::evt_0007] [^L1::evt_0008] [^L1::evt_0009] [^L1::evt_0011] [^L1::evt_0012] [^L1::evt_0013] [^L1::evt_0015] [^L1::evt_0016] [^L1::evt_0017] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0022] [^L1::evt_0023] [^L1::evt_0024] [^L1::evt_0025] [^L1::evt_0026] [^L1::evt_0027] [^L1::evt_0028] [^L1::evt_0030] [^L1::evt_0031] [^L1::evt_0032] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0037] [^L1::evt_0038] [^L1::evt_0039] [^L1::evt_0040] [^L1::evt_0041] [^L1::evt_0042] [^L1::evt_0043] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0049] [^L1::evt_0051]

- **The sensor version is variously reported as 7.09.0, 7.10.0, 7.11.0, 7.11.1, or 7.11 and above.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0006] [^L1::evt_0009] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0024] [^L1::evt_0027] [^L1::evt_0030] [^L1::evt_0033] [^L1::evt_0036] [^L1::evt_0039] [^L1::evt_0042] [^L1::evt_0045] [^L1::evt_0048] [^L1::evt_0051] [^M1::p1::seg1] [^M7::seg0]

- **Multiple faulting modules are reported for the BSOD event, including win32k.sys, ntoskrnl.exe, and csagent.sys, and a minidump path is identified.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0002] [^L1::evt_0005] [^L1::evt_0008] [^L1::evt_0011] [^L1::evt_0014] [^L1::evt_0017] [^L1::evt_0020] [^L1::evt_0023] [^L1::evt_0026] [^L1::evt_0029] [^L1::evt_0032] [^L1::evt_0035] [^L1::evt_0038] [^L1::evt_0041] [^L1::evt_0044] [^L1::evt_0047] [^L1::evt_0050]

- **The file's delivery status is reported as either delivered or rolled back.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0001] [^L1::evt_0004] [^L1::evt_0007] [^L1::evt_0013] [^L1::evt_0016] [^L1::evt_0019] [^L1::evt_0022] [^L1::evt_0025] [^L1::evt_0028] [^L1::evt_0031] [^L1::evt_0037] [^L1::evt_0040] [^L1::evt_0043] [^L1::evt_0049]

- **The IPC Template Type's sensor code provides either 20 or 21 inputs, conflicting with the expected 20 or defined 21 inputs.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^M1::p3::seg0] [^M1::p4::seg0] [^M2::p1::seg1] [^M8::seg2]

- **The sensor status is reported to be crashed, running, or rolled back, with conflicting information among the claims.**
  Rationale: Reconciler pre-flag: input claims disagreed before merge.
  Sources: [^L1::evt_0003] [^L1::evt_0012] [^L1::evt_0015] [^L1::evt_0018] [^L1::evt_0021] [^L1::evt_0027] [^L1::evt_0042] [^L1::evt_0051]

- **Rapid Response Content bundles and delivers multiple Template Instances, which are in production as instantiations of a specific Template Type.**
  Rationale: The evidence explicitly states that "Rapid Response Content: Consists of multiple Template Instances bundled together" and that "Rapid Response Content is delivered as 'Template Instances,' which are instantiations of a given Template Type." Furthermore, it notes that "a Template Instance was released to production as part of a Rapid Response Content update," confirming that these instantiations are indeed in production. [NLI override: contradiction prob=1.00 on chunks M1::p7::seg0 vs M7::seg2]
  Sources: [^M1::p1::seg1] [^M1::p5::seg1] [^M1::p7::seg0] [^M7::seg2]

- **Template Types represent a sensor capability, enabling new telemetry and detection, with parameters defined in a Template Type Definitions file and configured dynamically by Template Instances.**
  Rationale: The claim is directly supported by the provided evidence. Chunk M7::seg2 explicitly states that "Template Types represent a sensor capability that enables new telemetry and detection, and their runtime behavior is configured dynamically by the Template Instance." Chunk M1::p7::seg0 further specifies that the "Template Type Definitions file: Defines the parameters of each Template Type" and that "Template Instances are defined using a UI driven by the Template Type Definitions file." [NLI override: contradiction prob=1.00 on chunks M1::p7::seg0 vs M7::seg2]
  Sources: [^M1::p7::seg0] [^M7::seg2]


## References

[^L1::evt_0001]: **channel_file_delivery** at 2024-07-19T04:06:49Z  - event_id: evt_0001 - host_id: host_def456 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0002]: **bsod_event** at 2024-07-19T05:00:57Z  - event_id: evt_0002 - host_id: host_jkl012 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0003]: **falcon_sensor_status** at 2024-07-19T04:23:44Z  - event_id: evt_0003 - host_id: host_yza567 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0004]: **channel_file_delivery** at 2024-07-19T04:25:35Z  - event_id: evt_0004 - host_id: host_abc123 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0005]: **bsod_event** at 2024-07-19T06:17:59Z  - event_id: evt_0005 - host_id: host_jkl012 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0006]: **falcon_sensor_status** at 2024-07-19T05:54:33Z  - event_id: evt_0006 - host_id: host_yza567 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0007]: **channel_file_delivery** at 2024-07-19T05:15:57Z  - event_id: evt_0007 - host_id: host_bcd890 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0008]: **bsod_event** at 2024-07-19T07:10:38Z  - event_id: evt_0008 - host_id: host_ghi789 - stop_code: 0x0000003B - faulting_m... — L1 (json)
[^L1::evt_0009]: **falcon_sensor_status** at 2024-07-19T04:58:47Z  - event_id: evt_0009 - host_id: host_ghi789 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0011]: **bsod_event** at 2024-07-19T07:51:25Z  - event_id: evt_0011 - host_id: host_pqr678 - stop_code: 0x0000007E - faulting_m... — L1 (json)
[^L1::evt_0012]: **falcon_sensor_status** at 2024-07-19T07:19:15Z  - event_id: evt_0012 - host_id: host_abc123 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0013]: **channel_file_delivery** at 2024-07-19T05:43:21Z  - event_id: evt_0013 - host_id: host_def456 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0014]: **bsod_event** at 2024-07-19T05:20:03Z  - event_id: evt_0014 - host_id: host_yza567 - stop_code: 0x0000007E - faulting_m... — L1 (json)
[^L1::evt_0015]: **falcon_sensor_status** at 2024-07-19T04:12:30Z  - event_id: evt_0015 - host_id: host_def456 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0016]: **channel_file_delivery** at 2024-07-19T07:53:33Z  - event_id: evt_0016 - host_id: host_def456 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0017]: **bsod_event** at 2024-07-19T05:43:47Z  - event_id: evt_0017 - host_id: host_def456 - stop_code: 0x0000007E - faulting_m... — L1 (json)
[^L1::evt_0018]: **falcon_sensor_status** at 2024-07-19T04:44:24Z  - event_id: evt_0018 - host_id: host_pqr678 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0019]: **channel_file_delivery** at 2024-07-19T07:03:00Z  - event_id: evt_0019 - host_id: host_jkl012 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0020]: **bsod_event** at 2024-07-19T06:46:20Z  - event_id: evt_0020 - host_id: host_def456 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0021]: **falcon_sensor_status** at 2024-07-19T06:06:13Z  - event_id: evt_0021 - host_id: host_ghi789 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0022]: **channel_file_delivery** at 2024-07-19T04:59:58Z  - event_id: evt_0022 - host_id: host_yza567 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0023]: **bsod_event** at 2024-07-19T05:02:32Z  - event_id: evt_0023 - host_id: host_abc123 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0024]: **falcon_sensor_status** at 2024-07-19T04:18:04Z  - event_id: evt_0024 - host_id: host_mno345 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0025]: **channel_file_delivery** at 2024-07-19T04:58:03Z  - event_id: evt_0025 - host_id: host_pqr678 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0026]: **bsod_event** at 2024-07-19T06:55:32Z  - event_id: evt_0026 - host_id: host_stu901 - stop_code: 0x0000003B - faulting_m... — L1 (json)
[^L1::evt_0027]: **falcon_sensor_status** at 2024-07-19T05:07:20Z  - event_id: evt_0027 - host_id: host_ghi789 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0028]: **channel_file_delivery** at 2024-07-19T05:56:59Z  - event_id: evt_0028 - host_id: host_bcd890 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0029]: **bsod_event** at 2024-07-19T04:59:53Z  - event_id: evt_0029 - host_id: host_pqr678 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0030]: **falcon_sensor_status** at 2024-07-19T07:26:22Z  - event_id: evt_0030 - host_id: host_def456 - sensor_version: 7.11.0 -... — L1 (json)
[^L1::evt_0031]: **channel_file_delivery** at 2024-07-19T06:51:20Z  - event_id: evt_0031 - host_id: host_ghi789 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0032]: **bsod_event** at 2024-07-19T06:42:51Z  - event_id: evt_0032 - host_id: host_stu901 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0033]: **falcon_sensor_status** at 2024-07-19T06:07:48Z  - event_id: evt_0033 - host_id: host_bcd890 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0035]: **bsod_event** at 2024-07-19T07:25:02Z  - event_id: evt_0035 - host_id: host_yza567 - stop_code: 0x0000007E - faulting_m... — L1 (json)
[^L1::evt_0036]: **falcon_sensor_status** at 2024-07-19T05:20:08Z  - event_id: evt_0036 - host_id: host_def456 - sensor_version: 7.11.1 -... — L1 (json)
[^L1::evt_0037]: **channel_file_delivery** at 2024-07-19T04:00:53Z  - event_id: evt_0037 - host_id: host_vwx234 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0038]: **bsod_event** at 2024-07-19T07:28:03Z  - event_id: evt_0038 - host_id: host_yza567 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0039]: **falcon_sensor_status** at 2024-07-19T07:49:49Z  - event_id: evt_0039 - host_id: host_mno345 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0040]: **channel_file_delivery** at 2024-07-19T07:28:12Z  - event_id: evt_0040 - host_id: host_pqr678 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0041]: **bsod_event** at 2024-07-19T07:32:37Z  - event_id: evt_0041 - host_id: host_yza567 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0042]: **falcon_sensor_status** at 2024-07-19T04:05:19Z  - event_id: evt_0042 - host_id: host_vwx234 - sensor_version: 7.11.0 -... — L1 (json)
[^L1::evt_0043]: **channel_file_delivery** at 2024-07-19T05:05:23Z  - event_id: evt_0043 - host_id: host_mno345 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0044]: **bsod_event** at 2024-07-19T07:59:45Z  - event_id: evt_0044 - host_id: host_jkl012 - stop_code: 0x00000050 - faulting_m... — L1 (json)
[^L1::evt_0045]: **falcon_sensor_status** at 2024-07-19T07:27:41Z  - event_id: evt_0045 - host_id: host_def456 - sensor_version: 7.10.0 -... — L1 (json)
[^L1::evt_0047]: **bsod_event** at 2024-07-19T06:24:05Z  - event_id: evt_0047 - host_id: host_mno345 - stop_code: 0x0000003B - faulting_m... — L1 (json)
[^L1::evt_0048]: **falcon_sensor_status** at 2024-07-19T07:14:40Z  - event_id: evt_0048 - host_id: host_jkl012 - sensor_version: 7.09.0 -... — L1 (json)
[^L1::evt_0049]: **channel_file_delivery** at 2024-07-19T05:59:37Z  - event_id: evt_0049 - host_id: host_pqr678 - channel_file_id: 291 -... — L1 (json)
[^L1::evt_0050]: **bsod_event** at 2024-07-19T05:07:41Z  - event_id: evt_0050 - host_id: host_def456 - stop_code: 0xDEADDEAD - faulting_m... — L1 (json)
[^L1::evt_0051]: **falcon_sensor_status** at 2024-07-19T06:40:38Z  - event_id: evt_0051 - host_id: host_abc123 - sensor_version: 7.10.0 -... — L1 (json)
[^M1::p12::seg0]: `1: kd> !pte ffffd603`0000006a`   `VA ffffd6030000006a PXE at FFFFFE7F3F9FCD60    PPE at FFFFFE7F3F9AC060    PDE at FFFF... — M1 (pdf)
[^M1::p1::seg0]: ## External Technical Root Cause Analysis — Channel File 291   ## **INTRODUCTION**   This report elaborates on the infor... — M1 (pdf)
[^M1::p1::seg1]: is behavioral heuristics, separate and distinct from CrowdStrike’s on-sensor AI prevention and detection capabilities.... — M1 (pdf)
[^M1::p2::seg1]: valuated, specifying a comparison against the 21st input value. The Content Interpreter expected only 20 values. Therefo... — M1 (pdf)
[^M1::p3::seg0]: ## **FINDINGS AND MITIGATIONS**   **1. The number of fields in the IPC Template Type was not validated at sensor compile... — M1 (pdf)
[^M1::p3::seg1]: d that used a non-wildcard matching criterion for the 21st input, the Content Interpreter performed an out-of-bounds rea... — M1 (pdf)
[^M1::p4::seg0]: are being backported to all Windows sensor versions 7.11 and above through a sensor software hotfix release. This releas... — M1 (pdf)
[^M1::p4::seg1]: tional expectations and to validate the creation of telemetry and detection alerts. Part of this testing included defini... — M1 (pdf)
[^M1::p5::seg0]: Additionally, all future Template Types include test cases with additional scenarios that better reflect production usag... — M1 (pdf)
[^M1::p5::seg1]: test and was validated for use, and a Template Instance was released to production as part of a Rapid Response Content... — M1 (pdf)
[^M1::p6::seg0]: ## **Mitigation: Update Content Configuration System test procedures**   The Content Configuration System has been updat... — M1 (pdf)
[^M1::p6::seg1]: **INDEPENDENT THIRD-PARTY REVIEW**   CrowdStrike has engaged two independent third-party software security vendors to c... — M1 (pdf)
[^M1::p7::seg0]: ## **TECHNICAL DETAILS**   ## **Background and Terminology**   CrowdStrike delivers security content configuration updat... — M1 (pdf)
[^M1::p7::seg1]: nnel file.   - **Content Validator** : Checks the validity of channel files against their definition in the Template Typ... — M1 (pdf)
[^M1::p8::seg1]: rspace.   ## **Crash Dump Analysis**   To illustrate how the new Template Instances in Channel File 291 led to a system... — M1 (pdf)
[^M1::p9::seg0]: `PAGE_FAULT_IN_NONPAGED_AREA (50)`   `Invalid system memory was referenced.  This cannot be protected by try-except. Typ... — M1 (pdf)
[^M2::p1::seg0]: ## Executive Summary: Root Cause Analysis — Channel File 291   _**This document provides an executive summary of the fin... — M2 (pdf)
[^M2::p1::seg1]: On March 5, 2024, following a successful stress test, the first Rapid Response Content for Channel File 291 was released... — M2 (pdf)
[^M3::p1::seg1]: More broadly, I want to underscore that this was not a cyberattack from foreign threat actors. The incident was caused b... — M3 (pdf)
[^M3::p2::seg0]: I look forward to our discussion today about what happened, our subsequent diligent focus on restoring customer systems,... — M3 (pdf)
[^M3::p3::seg0]: Powered by the CrowdStrike Security Cloud, our Falcon Platform leverages real-time indicators of attack, threat intellig... — M3 (pdf)
[^M3::p4::seg0]: 2. **Testing** . During the development and testing phases, the scenarios tested did not include cases where the final i... — M3 (pdf)
[^M4::seg0]: --- title: Windows Security best practices for integrating and managing security tools | Microsoft Security Blog author:... — M4 (web)
[^M4::seg1]: og post, CrowdStrike describes the root cause as a memory safety issue—specifically a read out-of-bounds access violatio... — M4 (web)
[^M4::seg10]: rich set of capabilities such as system event callbacks for process and thread creation and filter drivers which can wat... — M4 (web)
[^M4::seg4]: je csagent+0xe14f4 (fffff806`715114f4) fffff806`715114e2 450fb708 movzx r9d,word ptr [r8] fffff806`715114e6 eb08 jmp cs... — M4 (web)
[^M4::seg9]: \system\Controlset001\control\earlylaunch !reg querykey \REGISTRY\MACHINE\system\Controlset001\control\earlylaunch  As w... — M4 (web)
[^M5::seg0]: --- title: Widespread IT Outage Due to CrowdStrike Update | CISA url: https://www.cisa.gov/news-events/alerts/2024/07/19... — M5 (web)
[^M5::seg1]: es customers to “follow the Tech Alerts for latest updates as they happen.” - A “Preliminary Incident Review,” which pro... — M5 (web)
[^M5::seg2]: actors have been distributing a malicious ZIP archive file. This activity appears to be targeting Latin America-based C... — M5 (web)
[^M6::seg0]: --- title: 2024 CrowdStrike-related IT outages - Wikipedia url: https://en.wikipedia.org/wiki/2024_CrowdStrike-related_I... — M6 (web)
[^M6::seg1]: d by CrowdStrike to its clients to enable their computers to address new threats.[12]  CrowdStrike's own post-incident i... — M6 (web)
[^M6::seg12]: 0] and several banks in the Philippines, including RCBC, Metrobank, LandBank, BDO, UnionBank, BPI, and PNB.[151][152] E-... — M6 (web)
[^M6::seg13]: 160] Sense Bank in Ukraine experienced outages due to the update.[161]  Paraguayan banks ueno and Banco Continental were... — M6 (web)
[^M6::seg15]: card processing during the morning.[196]  Malaysia's railway operator, Keretapi Tanah Melayu, confirmed that its KITS t... — M6 (web)
[^M6::seg18]: sent off the air for five and a half hours. Mercedes AMG PETRONAS F1 Team (which is sponsored by CrowdStrike) also suff... — M6 (web)
[^M6::seg19]: [232] The operations of the 2024 Summer Olympics, scheduled to start the following week in Paris, France, were also affe... — M6 (web)
[^M6::seg2]: 09:45 UTC, Kurtz confirmed that the fix was deployed[26][27] and that the problem was not the result of a cyberattack.[8... — M6 (web)
[^M6::seg24]: of dollars in revenue he said the company had lost in the incident.[285]  Chinese cybersecurity companies such as 360 Se... — M6 (web)
[^M6::seg25]: t are household names".[294] Security experts suggested more redundancy to avoid single points of failure,[292] wider us... — M6 (web)
[^M6::seg29]: 19 July 2024). "CrowdStrike Falcon blue screen issue updates". *Eye*. Retrieved 19 July 2024.`{{cite web}}`  : CS1 maint... — M6 (web)
[^M6::seg30]: on 25 July 2024. Retrieved 19 July 2024. - Warren, Tom (19 July 2024). "Microsoft on CrowdStrike Outage: Have You Tried... — M6 (web)
[^M6::seg4]: liability to "fees paid", effectively a refund. Larger customers may have negotiated different terms.[52]  In the EU, i... — M6 (web)
[^M6::seg46]: rchived from the original on 22 July 2024. Retrieved 19 July 2024. - "Middletown police issue 'urgent' alert, confirming... — M6 (web)
[^M6::seg5]: ority activated an emergency response after airline websites and automatic check-in malfunctioned. The booking systems o... — M6 (web)
[^M6::seg54]: på grund av it-problem". *SVT Nyheter*(in Swedish). Archived from the original on 25 July 2024. Retrieved 19 July 2024.... — M6 (web)
[^M7::seg0]: --- title: Falcon Content Update Preliminary Post Incident Report | CrowdStrike url: https://www.crowdstrike.com/en-us/b... — M7 (web)
[^M7::seg2]: se Content  Rapid Response Content is used to perform a variety of behavioral pattern-matching operations on the sensor... — M7 (web)
[^M7::seg4]: validated for use.  Template Instance Release via Channel File 291: On March 05, 2024, following the successful stress t... — M7 (web)
[^M8::seg0]: --- title: CrowdStrike outage explained: What caused it and what’s next author: Sean Michael Kerner url: https://www.tec... — M8 (web)
[^M8::seg1]: issue.  Falcon hooks into the Microsoft Windows OS as a Windows kernel process. The process has high privileges, giving... — M8 (web)
[^M8::seg2]: ued a preliminary Post Incident Review (PIR). According to the PIR, there was a flaw in CrowdStrike's Content Validator... — M8 (web)
[^M8::seg3]: mentation. - A new "system of concentric rings" approach for rolling out updates has been implemented. - Customers can n... — M8 (web)
[^M8::seg5]: o not the same in macOS or Linux. Those OSes have different integration points to limit potential risk.  However, there... — M8 (web)
[^M8::seg6]: It was initially estimated that it could potentially take months for some organizations to entirely recover all affect... — M8 (web)
