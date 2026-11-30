// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @notice trusted issuers, revocations, lab hours and audit hashes for the campus lab demo.
/// @dev holds only addresses, hashes and schedule numbers, never personal details.
/// a successful call to a two-admin function may only record an approval. clients must look for
/// ChangeExecuted with the expected action id and then read the resulting state.
contract CampusLabAccess {
    enum CredentialType {
        Enrollment,
        SafetyTraining,
        LabPermission
    }

    enum Role {
        None,
        Admin,
        Issuer,
        Recorder
    }

    struct IssuerInfo {
        bool registered;
        bool active;
        CredentialType credentialType;
    }

    // days use bit 0 for monday through bit 6 for sunday
    struct Schedule {
        bool active;
        uint8 daysMask;
        uint16 openMinute;
        uint16 closeMinute;
    }

    struct Approval {
        address admin;
        uint64 approvedAt;
        uint64 adminEpoch;
    }

    string public constant TIMEZONE = "America/Chicago";
    uint256 public constant APPROVAL_WINDOW = 1 days;

    /// @notice public id of this deployment and the eip-712 domain salt. a credential signed for a
    /// deployment with a different salt does not match this one, even when the chain id and
    /// contract address repeat after a local chain reset.
    /// @dev mixes the deploy script's random input with this block, so reusing an input still
    /// gives a new salt.
    bytes32 public immutable deploymentSalt;
    uint256 public constant MIN_ADMINS = 2;
    uint16 public constant MINUTES_PER_DAY = 1440;
    uint8 private constant ALL_DAYS = 0x7f;

    mapping(address => Role) public roleOf;
    mapping(address => bool) public isAdmin;
    uint256 public adminCount;
    address public recorder;

    mapping(address => IssuerInfo) private issuers;
    uint256[3] public activeIssuerCount;

    // issuer address => credential hash => revoked by that issuer
    mapping(address => mapping(bytes32 => bool)) private revokedBy;

    // lab id => access role => schedule
    mapping(bytes32 => mapping(bytes32 => Schedule)) private schedules;

    // bumped on every set or clear of a lab and role, so older pending approvals stop matching
    mapping(bytes32 => mapping(bytes32 => uint64)) public scheduleEpoch;

    // access attempt id => audit hash
    mapping(uint256 => bytes32) public auditHashOf;

    mapping(bytes32 => Approval) public approvals;
    // bumped whenever an admin is removed so their pending approvals stop counting
    uint64 public adminEpoch;

    event ChangeApproved(bytes32 indexed actionId, address indexed admin, bytes4 indexed selector);
    event ApprovalCancelled(bytes32 indexed actionId, address indexed admin);
    event ChangeExecuted(bytes32 indexed actionId, address indexed firstAdmin, address indexed secondAdmin);
    event AdminAdded(address indexed admin);
    event AdminRemoved(address indexed admin);
    event IssuerAdded(address indexed issuer, CredentialType credentialType);
    event IssuerRemoved(address indexed issuer, CredentialType credentialType);
    event RecorderChanged(address indexed previousRecorder, address indexed newRecorder);
    event ScheduleSet(bytes32 indexed labId, bytes32 indexed role, uint8 daysMask, uint16 openMinute, uint16 closeMinute);
    event ScheduleCleared(bytes32 indexed labId, bytes32 indexed role, address indexed admin);
    event CredentialRevoked(address indexed issuer, CredentialType credentialType, bytes32 indexed credentialHash);
    event AuditRecorded(uint256 indexed attemptId, bytes32 auditHash);

    error NotAdmin();
    error NotRecorder();
    error NotActiveIssuer();
    error ZeroAddress();
    error ZeroValue();
    error AddressInUse(address account);
    error TooFewAdmins();
    error NotAnAdmin(address account);
    error IssuerAlreadyActive(address issuer);
    error IssuerTypeMismatch(address issuer);
    error LastIssuerOfType(CredentialType credentialType);
    error AlreadyApproved();
    error NoApprovalToCancel();
    error InvalidSchedule();
    error NoSchedule();
    error InvalidTime();
    error AlreadyRevoked();
    error AuditAlreadyRecorded(uint256 attemptId);

    modifier onlyAdmin() {
        if (!isAdmin[msg.sender]) revert NotAdmin();
        _;
    }

    /// @param initialAdmins at least two distinct admin addresses
    /// @param initialIssuers one issuer per credential type, indexed by CredentialType
    /// @param initialRecorder the only address allowed to append audit hashes
    /// @param saltInput fresh random bytes32 from the deploy script, never zero
    constructor(address[] memory initialAdmins, address[3] memory initialIssuers, address initialRecorder, bytes32 saltInput) {
        if (saltInput == bytes32(0)) revert ZeroValue();
        deploymentSalt = keccak256(abi.encode(saltInput, block.chainid, address(this), block.number, block.timestamp, block.prevrandao));
        if (initialAdmins.length < MIN_ADMINS) revert TooFewAdmins();
        for (uint256 i = 0; i < initialAdmins.length; i++) {
            _claim(initialAdmins[i], Role.Admin);
            isAdmin[initialAdmins[i]] = true;
            emit AdminAdded(initialAdmins[i]);
        }
        adminCount = initialAdmins.length;

        for (uint256 i = 0; i < 3; i++) {
            _claim(initialIssuers[i], Role.Issuer);
            _activateIssuer(initialIssuers[i], CredentialType(i));
        }

        _claim(initialRecorder, Role.Recorder);
        recorder = initialRecorder;
        emit RecorderChanged(address(0), initialRecorder);
    }

    // admin changes, each needs two different admins

    function addAdmin(address account) external onlyAdmin {
        if (account == address(0)) revert ZeroAddress();
        if (roleOf[account] != Role.None) revert AddressInUse(account);
        if (!_approve(this.addAdmin.selector, keccak256(abi.encode(this.addAdmin.selector, account)))) return;
        roleOf[account] = Role.Admin;
        isAdmin[account] = true;
        adminCount++;
        emit AdminAdded(account);
    }

    function removeAdmin(address account) external onlyAdmin {
        if (!isAdmin[account]) revert NotAnAdmin(account);
        if (adminCount <= MIN_ADMINS) revert TooFewAdmins();
        if (!_approve(this.removeAdmin.selector, keccak256(abi.encode(this.removeAdmin.selector, account)))) return;
        roleOf[account] = Role.None;
        isAdmin[account] = false;
        adminCount--;
        adminEpoch++;
        emit AdminRemoved(account);
    }

    function addIssuer(address issuer, CredentialType credentialType) external onlyAdmin {
        if (issuer == address(0)) revert ZeroAddress();
        IssuerInfo memory info = issuers[issuer];
        if (info.registered) {
            // a former issuer may return, but only for the type it had before
            if (info.active) revert IssuerAlreadyActive(issuer);
            if (info.credentialType != credentialType) revert IssuerTypeMismatch(issuer);
        } else if (roleOf[issuer] != Role.None) {
            revert AddressInUse(issuer);
        }
        if (!_approve(this.addIssuer.selector, keccak256(abi.encode(this.addIssuer.selector, issuer, credentialType)))) return;
        roleOf[issuer] = Role.Issuer;
        _activateIssuer(issuer, credentialType);
    }

    function removeIssuer(address issuer) external onlyAdmin {
        IssuerInfo memory info = issuers[issuer];
        if (!info.active) revert NotActiveIssuer();
        if (activeIssuerCount[uint8(info.credentialType)] <= 1) revert LastIssuerOfType(info.credentialType);
        if (!_approve(this.removeIssuer.selector, keccak256(abi.encode(this.removeIssuer.selector, issuer)))) return;
        issuers[issuer].active = false;
        activeIssuerCount[uint8(info.credentialType)]--;
        emit IssuerRemoved(issuer, info.credentialType);
    }

    function setRecorder(address newRecorder) external onlyAdmin {
        if (newRecorder == address(0)) revert ZeroAddress();
        if (roleOf[newRecorder] != Role.None) revert AddressInUse(newRecorder);
        if (!_approve(this.setRecorder.selector, keccak256(abi.encode(this.setRecorder.selector, newRecorder)))) return;
        address previous = recorder;
        roleOf[previous] = Role.None;
        roleOf[newRecorder] = Role.Recorder;
        recorder = newRecorder;
        emit RecorderChanged(previous, newRecorder);
    }

    // lab hours

    /// @notice sets or replaces a role's hours, which can widen access, so two admins must approve.
    /// @dev the approval covers the current scheduleEpoch, so approvals made before any later
    /// set or clear of this lab and role never count.
    /// @param daysMask bit 0 monday through bit 6 sunday
    /// @param openMinute first allowed minute of the day, inclusive
    /// @param closeMinute first denied minute of the day, exclusive, at most 1440
    function setSchedule(bytes32 labId, bytes32 role, uint8 daysMask, uint16 openMinute, uint16 closeMinute)
        external
        onlyAdmin
    {
        if (labId == bytes32(0) || role == bytes32(0)) revert ZeroValue();
        if (daysMask == 0 || daysMask > ALL_DAYS) revert InvalidSchedule();
        if (openMinute >= closeMinute || closeMinute > MINUTES_PER_DAY) revert InvalidSchedule();
        bytes32 actionId = keccak256(
            abi.encode(
                this.setSchedule.selector, labId, role, daysMask, openMinute, closeMinute, scheduleEpoch[labId][role]
            )
        );
        if (!_approve(this.setSchedule.selector, actionId)) return;
        schedules[labId][role] = Schedule(true, daysMask, openMinute, closeMinute);
        scheduleEpoch[labId][role]++;
        emit ScheduleSet(labId, role, daysMask, openMinute, closeMinute);
    }

    /// @notice removes a role's hours, which only tightens access, so one admin is enough.
    /// @dev also voids every pending setSchedule approval for this lab and role.
    function clearSchedule(bytes32 labId, bytes32 role) external onlyAdmin {
        if (!schedules[labId][role].active) revert NoSchedule();
        delete schedules[labId][role];
        scheduleEpoch[labId][role]++;
        emit ScheduleCleared(labId, role, msg.sender);
    }

    /// @notice checks a local time that the caller supplies against a role's hours.
    /// @dev the contract never reads a clock for this. block.timestamp is utc and solidity has no
    /// time zone or daylight saving rules, so the backend converts its own clock to
    /// America/Chicago and passes the weekday and minute. a missing or removed schedule returns false.
    /// @param weekday 0 for monday through 6 for sunday, in America/Chicago
    /// @param minuteOfDay minutes since local midnight in America/Chicago, 0 to 1439
    function isWithinHours(bytes32 labId, bytes32 role, uint8 weekday, uint16 minuteOfDay)
        external
        view
        returns (bool)
    {
        if (weekday > 6 || minuteOfDay >= MINUTES_PER_DAY) revert InvalidTime();
        Schedule memory s = schedules[labId][role];
        if (!s.active) return false;
        if (s.daysMask & (uint8(1) << weekday) == 0) return false;
        return minuteOfDay >= s.openMinute && minuteOfDay < s.closeMinute;
    }

    function getSchedule(bytes32 labId, bytes32 role) external view returns (Schedule memory) {
        return schedules[labId][role];
    }

    // issuers and revocations

    /// @notice every lab needs all three credential types, there is no setting to lower this.
    function requiredCredentialTypes() external pure returns (CredentialType[3] memory) {
        return [CredentialType.Enrollment, CredentialType.SafetyTraining, CredentialType.LabPermission];
    }

    function getIssuer(address issuer) external view returns (IssuerInfo memory) {
        return issuers[issuer];
    }

    function isAuthorizedIssuer(address issuer, CredentialType credentialType) external view returns (bool) {
        IssuerInfo memory info = issuers[issuer];
        return info.active && info.credentialType == credentialType;
    }

    /// @notice records that the calling issuer revoked one of its credentials.
    /// @dev stored under the caller's address, so it never affects another issuer's credentials.
    function revoke(bytes32 credentialHash) external {
        IssuerInfo memory info = issuers[msg.sender];
        if (!info.active) revert NotActiveIssuer();
        if (credentialHash == bytes32(0)) revert ZeroValue();
        if (revokedBy[msg.sender][credentialHash]) revert AlreadyRevoked();
        revokedBy[msg.sender][credentialHash] = true;
        emit CredentialRevoked(msg.sender, info.credentialType, credentialHash);
    }

    /// @param issuer the address that signed the credential, recovered from its signature
    function isRevoked(address issuer, bytes32 credentialHash) external view returns (bool) {
        return revokedBy[issuer][credentialHash];
    }

    // audit log

    function recordAudit(uint256 attemptId, bytes32 auditHash) external {
        if (msg.sender != recorder) revert NotRecorder();
        if (auditHash == bytes32(0)) revert ZeroValue();
        if (auditHashOf[attemptId] != bytes32(0)) revert AuditAlreadyRecorded(attemptId);
        auditHashOf[attemptId] = auditHash;
        emit AuditRecorded(attemptId, auditHash);
    }

    // internals

    function _claim(address account, Role role) private {
        if (account == address(0)) revert ZeroAddress();
        if (roleOf[account] != Role.None) revert AddressInUse(account);
        roleOf[account] = role;
    }

    function _activateIssuer(address issuer, CredentialType credentialType) private {
        issuers[issuer] = IssuerInfo(true, true, credentialType);
        activeIssuerCount[uint8(credentialType)]++;
        emit IssuerAdded(issuer, credentialType);
    }

    /// @notice withdraws an approval the caller made, so nobody can complete it.
    function cancelApproval(bytes32 actionId) external onlyAdmin {
        if (approvals[actionId].admin != msg.sender) revert NoApprovalToCancel();
        delete approvals[actionId];
        emit ApprovalCancelled(actionId, msg.sender);
    }

    // first call records an approval, a matching call from a different admin runs the change.
    // callers must check for ChangeExecuted, a call that only records an approval also succeeds.
    function _approve(bytes4 selector, bytes32 actionId) private returns (bool) {
        Approval memory a = approvals[actionId];
        bool pending = a.admin != address(0) && isAdmin[a.admin] && a.adminEpoch == adminEpoch
            && block.timestamp <= a.approvedAt + APPROVAL_WINDOW;
        if (pending) {
            if (a.admin == msg.sender) revert AlreadyApproved();
            delete approvals[actionId];
            emit ChangeExecuted(actionId, a.admin, msg.sender);
            return true;
        }
        approvals[actionId] = Approval(msg.sender, uint64(block.timestamp), adminEpoch);
        emit ChangeApproved(actionId, msg.sender, selector);
        return false;
    }
}
