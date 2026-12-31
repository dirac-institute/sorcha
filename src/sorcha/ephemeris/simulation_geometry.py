import math
import healpy as hp
import numpy as np
from sorcha.ephemeris.simulation_constants import (
    RADIUS_EARTH_KM,
    SPEED_OF_LIGHT,
    ECL_TO_EQ_ROTATION_MATRIX,
    EQ_TO_ECL_ROTATION_MATRIX,
)
import spiceypy as spice


def ecliptic_to_equatorial(v, rot_mat=ECL_TO_EQ_ROTATION_MATRIX):
    """
    Converts an ecliptic-aligned vector to an equatorially-aligned vector

    Parameters
    ----------
    v: array (3 entries)
        vector
    rot_mat: 2D array (3x3 matrix), default=ECL_TO_EQ_ROTATION_MATRIX
        Rotation matrix. Default is the matrix that computes the ecliptic to equatorial conversion
    Returns
    -------
    v: array (3 entries)
        Rotated vector
    """
    return np.dot(v, rot_mat)


def equatorial_to_ecliptic(v, rot_mat=EQ_TO_ECL_ROTATION_MATRIX):
    """
    Converts an equatorially-aligned vector to an ecliptic-aligned vector

    Parameters
    ----------
    v: array (3 entries)
        vector
    rot_mat: 2D array (3x3 matrix), default=EQ_TO_ECL_ROTATION_MATRIX
        Rotation matrix. Default is the matrix that computes the equatorial to ecliptic conversion
    Returns
    -------
    v: array (3 entries)
        Rotated vector
    """
    return np.dot(v, rot_mat)


def integrate_light_time(sim, ex, t, r_obs, lt0=0, iter=3, speed_of_light=SPEED_OF_LIGHT):
    """
    Performs the light travel time correction between object and observatory iteratively for the object at a given reference time

    Parameters
    ----------
    sim: simulation
        Rebound simulation object
    ex: simulation extras
        ASSIST simulation extras
    t: float
        Target time
    r_obs: array (3 entries)
        Observatory position at time t
    lt0: float, default=0
        First guess for light travel time
    iter: int, default=3
        Number of iterations
    speed_of_light: float, default=SPEED_OF_LIGHT
        Speed of light for the calculation (default is SPEED_OF_LIGHT constant)
    Returns
    -------
    rho: array
        Object-observatory vector
    rho_mag: float
        Magnitude of rho vector
    lt: float
        Light travel time
    target: array
        Object position vector at t-lt
    vtarget: array
        Object velocity at t-lt
    """
    lt = lt0
    rx = float(r_obs[0])
    ry = float(r_obs[1])
    rz = float(r_obs[2])
    # Use REBOUND's internal _particles pointer when available to avoid per-iteration proxy overhead
    p0_ptr = getattr(sim, "_particles", None)
    if p0_ptr is None:
        p0_ptr = sim.particles
    for _ in range(iter):
        ex.integrate_or_interpolate(t - lt)
        p0 = p0_ptr[0]
        dx = p0.x - rx
        dy = p0.y - ry
        dz = p0.z - rz
        rho_mag = math.sqrt(dx * dx + dy * dy + dz * dz)
        lt = rho_mag / speed_of_light
    target = np.array((p0.x, p0.y, p0.z), dtype=np.float64)
    vtarget = np.array((p0.vx, p0.vy, p0.vz), dtype=np.float64)
    rho = np.array((dx, dy, dz), dtype=np.float64)
    # Compute a second value to get rates (need v_obs)
    return rho, rho_mag, lt, target, vtarget


def get_hp_neighbors(ra_c, dec_c, search_radius, nside=32, nested=True):
    """
    Queries the healpix grid for pixels near the given RA/Dec with a given search radius

    Parameters
    ----------
    ra_c: float
        Target RA
    dec_c: float
        Target dec
    search_radius: float
        Radius for the query
    nside: int, default=32
        healpix nside
    nested: boolean, default=True
        Defines the ordering scheme for the healpix ordering. True (default) means a NESTED ordering
    Returns
    -------
    res: list
        List of healpix pixels
    """
    sr = search_radius * np.pi / 180.0
    phi_c = ra_c * np.pi / 180.0
    theta_c = np.pi / 2.0 - dec_c * np.pi / 180.0

    vec = hp.ang2vec(theta_c, phi_c)
    res = hp.query_disc(nside, vec, sr, nest=nested, inclusive=True)

    return res


def ra_dec2vec(ra, dec):
    """
    Converts a RA/Dec pair to a unit vector on the sphere
    Parameters
    ----------
    ra: float
        Target RA
    dec: float
        Target dec
    Returns
    -------
    : array
        Unit vector
    """
    radeg = np.pi / 180.0
    x = np.cos(ra * radeg) * np.cos(dec * radeg)
    y = np.sin(ra * radeg) * np.cos(dec * radeg)
    z = np.sin(dec * radeg)
    return np.array((x, y, z)).T


def vec2ra_dec(vec):
    """
    Decomposes a unit vector on the sphere into a RA/Dec pair
    Parameters
    ----------
    vec : array
        Unit vector
    Returns
    -------
    ra: float
        Target RA
    dec: float
        Target dec
    """
    radeg = 180.0 / np.pi
    x = vec[0]
    y = vec[1]
    z = vec[2]
    ra = radeg * np.arctan2(y, x) % 360
    dec = radeg * np.arcsin(z)
    return ra, dec


def barycentricObservatoryRates(
    et, obsCode, observatories, Rearth=RADIUS_EARTH_KM, delta_et=10, et_1962=None, obs_vec=None
):
    """
    Computes the position and rate of motion for the observatory in barycentric coordinates

    Parameters
    ----------
    et: float
        JPL ephemeris time
    obsCode: str
        MPC observatory code
    observatories: Observatory
        Observatory object with spherical representations for the obsCode
    Rearth: float, default=RADIUS_EARTH_KM
        Radius of the Earth units[km]
    delta_et: float, default=10
        Difference in ephemeris time (in seconds) to derive the rotation matrix from the fixed Earth equatorial frame to J2000
    et_1962: float, optional
        Precomputed SPICE ephemeris time for "1962-Jan-20" to avoid repeated string parsing.
    obs_vec: array (3,), optional
        Precomputed geocentric unit observatory vector.
    Returns
    -------
     : array
        Position of the observatory (baricentric)
     : array
        Velocity of the observatory (baricentric)
    """
    # This JPL's quoted Earth radius (km)
    # et is JPL's internal time
    # Get the barycentric position of Earth
    posvel, _ = spice.spkezr("EARTH", et, "J2000", "NONE", "SSB")
    pos = posvel[0:3]
    vel = posvel[3:6]
    # Get the matrix that rotates from the Earth's equatorial body fixed frame to the J2000 equatorial frame.
    if et_1962 is None:
        et_1962 = spice.str2et("1962-Jan-20")
    frame = "ITRF93" if et >= et_1962 else "IAU_EARTH"
    m = spice.pxform(frame, "J2000", et)
    mp = spice.pxform(frame, "J2000", et + delta_et)
    mm = spice.pxform(frame, "J2000", et - delta_et)
    # Get the MPC's unit vector from the geocenter to
    # the observatory
    if obs_vec is None:
        obs_vec = np.asarray(observatories.ObservatoryXYZ[obsCode], dtype=np.float64)
    # Carry out the rotation and scale
    mVec = np.dot(m, obs_vec) * Rearth
    mVecp = np.dot(mp, obs_vec) * Rearth
    mVecm = np.dot(mm, obs_vec) * Rearth
    return pos + mVec, vel + (mVecp - mVecm) / (2 * delta_et)
