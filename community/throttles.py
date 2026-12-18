from rest_framework.throttling import ScopedRateThrottle


class CommunityAttendanceReadThrottle(ScopedRateThrottle):
    scope = "community_attendance_read"


class CommunityAttendanceWriteThrottle(ScopedRateThrottle):
    scope = "community_attendance_write"
