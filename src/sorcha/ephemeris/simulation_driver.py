from dataclasses import dataclass
import math

import numpy as np
import pandas as pd
import spiceypy as spice

from sorcha.ephemeris.simulation_setup import (
    create_assist_ephemeris,
    furnish_spiceypy,
    generate_simulations,
)
from sorcha.ephemeris.simulation_constants import *
from sorcha.ephemeris.simulation_geometry import *
from sorcha.ephemeris.simulation_parsing import *
from sorcha.ephemeris.pixel_dict import PixelDict
from sorcha.modules.PPOutput import PPOutWriteCSV, PPOutWriteHDF5


@dataclass
class EphemerisGeometryParameters:
    """Data class for holding parameters related to ephemeris geometry"""

    obj_id: str = None
    mjd_tai: float = None
    rho: float = None
    rho_hat: float = None
    rho_mag: float = None
    r_ast: float = None
    v_ast: float = None


def get_vec(row, vecname):
    """
    Extracts a vector from a Pandas dataframe row.

    Parameters
    ----------
    row : row from the dataframe
    vecname : name of the vector

    Returns
    -------
    : 3D numpy array
    """
    return np.asarray([row[f"{vecname}_x"], row[f"{vecname}_y"], row[f"{vecname}_z"]])


def create_ephemeris(orbits_df, pointings_df, args, sconfigs):
    """Generate a set of observations given a collection of orbits
    and set of pointings.

    Parameters
    ----------
    orbits_df : pandas dataframe
        The dataframe containing the collection of orbits.
    pointings_df : pandas dataframe
        The dataframe containing the collection of telescope/camera pointings.
    args :
        Various arguments necessary for the calculation
    sconfigs:
        Dataclass of configuration file arguments.
        Various configuration parameters necessary for the calculation
        ang_fov : float
            The angular size (deg) of the field of view
        buffer : float
            The angular size (deg) of the buffer around the field of view.
            A buffer is required to allow for some motion between the time
            of the observation and the time of the picket (t_picket)
        picket_interval : float
            The interval (days) between picket calculations.  This is 1 day
            by default.  Current there is only one such interval, used for
            all objects.  It is currently possible for extremely fast-moving
            objects to be missed.  This will be remedied in future releases.
        obsCode : string
            The MPC code for the observatory.  (This is current a configuration
            parameter, but these should be included in the visit information,
            to allow for multiple observatories.
        nside : integer
            The nside value used for the HEALPIx calculations.  Must be a
            power of 2 (1, 2, 4, ...)  nside=64 is current default.
        n_sub_intervals: int
            Number of sub-intervals for the Lagrange interpolation (default: 101)

    Returns
    -------
    observations: pandas dataframe
        The dataframe of observations needed for Sorcha to continue

    Notes
    -------
    This works by calculating and regularly updating the sky-plane
    locations (unit vectors) of all the objects in the collection
    of orbits.  The HEALPix index for each of the locations is calculated.
    A dictionary with pixel indices as keys and lists of ObjIDs for
    those objects in each HEALPix tile as values is generated.  An individual
    one of these calculations is called a 'picket', as one element of a long
    picket fence.  Typically, the interval between pickets is one day.

    Given a specific pointing, the set of HEALPix tiles that are overlapped
    by the pointing (and a buffer region) is computed.  Then the precise
    locations of just those objects within that set of HEALPix tiles are
    computed.  Details for those that actually do land within the field
    of view are passed along.
    """
    verboselog = args.pplogger.info if args.loglevel else lambda *a, **k: None

    ang_fov = sconfigs.simulation.ar_ang_fov
    buffer = sconfigs.simulation.ar_fov_buffer

    ang_fov_buffer = ang_fov + buffer

    picket_interval = sconfigs.simulation.ar_picket
    obsCode = sconfigs.simulation.ar_obs_code
    nside = 2**sconfigs.simulation.ar_healpix_order
    n_sub_intervals = sconfigs.simulation.ar_n_sub_intervals

    ephemeris_csv_filename = None
    if args.output_ephemeris_file and args.outpath:
        ephemeris_csv_filename = os.path.join(args.outpath, args.output_ephemeris_file)

    verboselog("Building ASSIST ephemeris object.")
    ephem, gm_sun, gm_total = create_assist_ephemeris(args, sconfigs.auxiliary)
    verboselog("Furnishing SPICE kernels.")
    furnish_spiceypy(args, sconfigs.auxiliary)
    verboselog("Generating ASSIST+REBOUND simulations.")
    sim_dict = generate_simulations(ephem, gm_sun, gm_total, orbits_df, args)
    observatories = Observatory(args, sconfigs.auxiliary)

    rows = []

    column_names = (
        "ObjID",
        "FieldID",
        "fieldMJD_TAI",
        "fieldJD_TDB",
        "Range_LTC_km",
        "RangeRate_LTC_km_s",
        "RA_deg",
        "RARateCosDec_deg_day",
        "Dec_deg",
        "DecRate_deg_day",
        "Obj_Sun_x_LTC_km",
        "Obj_Sun_y_LTC_km",
        "Obj_Sun_z_LTC_km",
        "Obj_Sun_vx_LTC_km_s",
        "Obj_Sun_vy_LTC_km_s",
        "Obj_Sun_vz_LTC_km_s",
        "Obs_Sun_x_km",
        "Obs_Sun_y_km",
        "Obs_Sun_z_km",
        "Obs_Sun_vx_km_s",
        "Obs_Sun_vy_km_s",
        "Obs_Sun_vz_km_s",
        "phase_deg",
    )

    verboselog("Generating ephemeris...")

    # Pre-extract pointing columns as contiguous arrays to avoid per-row pandas Series overhead
    field_ids = pointings_df["FieldID"].to_numpy()
    mjd_tai_arr = pointings_df["observationMidpointMJD_TAI"].to_numpy(dtype=np.float64, copy=False)
    field_jd_tdb_arr = pointings_df["fieldJD_TDB"].to_numpy(dtype=np.float64, copy=False)
    field_ra_arr = pointings_df["fieldRA_deg"].to_numpy(dtype=np.float64, copy=False)
    field_dec_arr = pointings_df["fieldDec_deg"].to_numpy(dtype=np.float64, copy=False)

    visit_vectors = np.column_stack(
        (
            pointings_df["visit_vector_x"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["visit_vector_y"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["visit_vector_z"].to_numpy(dtype=np.float64, copy=False),
        )
    )
    r_obs_arr = np.column_stack(
        (
            pointings_df["r_obs_x"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["r_obs_y"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["r_obs_z"].to_numpy(dtype=np.float64, copy=False),
        )
    )
    v_obs_arr = np.column_stack(
        (
            pointings_df["v_obs_x"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["v_obs_y"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["v_obs_z"].to_numpy(dtype=np.float64, copy=False),
        )
    )
    r_sun_arr = np.column_stack(
        (
            pointings_df["r_sun_x"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["r_sun_y"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["r_sun_z"].to_numpy(dtype=np.float64, copy=False),
        )
    )
    v_sun_arr = np.column_stack(
        (
            pointings_df["v_sun_x"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["v_sun_y"].to_numpy(dtype=np.float64, copy=False),
            pointings_df["v_sun_z"].to_numpy(dtype=np.float64, copy=False),
        )
    )

    pixdict = PixelDict(
        float(field_jd_tdb_arr[0]),
        sim_dict,
        ephem,
        obsCode,
        observatories,
        picket_interval,
        nside,
        n_sub_intervals=n_sub_intervals,
    )

    jd_ref = ephem.jd_ref
    rad2deg = 180.0 / math.pi
    cos_fov_buffer = math.cos(ang_fov_buffer * (math.pi / 180.0))
    n_pointings = len(field_jd_tdb_arr)

    for idx in range(n_pointings):
        jd_tdb = float(field_jd_tdb_arr[idx])
        visit_vector = visit_vectors[idx]

        desigs = pixdict.get_designations(
            jd_tdb,
            float(field_ra_arr[idx]),
            float(field_dec_arr[idx]),
            ang_fov,
            visit_vector=visit_vector,
        )
        if not desigs:
            continue

        unit_vectors = pixdict.interpolate_unit_vectors(desigs, jd_tdb)
        mjd_tai = float(mjd_tai_arr[idx])
        r_obs = r_obs_arr[idx]
        vx, vy, vz = float(visit_vector[0]), float(visit_vector[1]), float(visit_vector[2])
        t_rel = jd_tdb - jd_ref

        for k, uv in unit_vectors.items():
            ux, uy, uz = float(uv[0]), float(uv[1]), float(uv[2])
            uv_norm = math.sqrt(ux * ux + uy * uy + uz * uz)
            if uv_norm == 0.0:
                continue
            cos_ang = (ux * vx + uy * vy + uz * vz) / uv_norm
            if cos_ang > cos_fov_buffer:
                v = sim_dict[k]
                sim, ex = v["sim"], v["ex"]
                rho, rho_mag, _, r_ast, v_ast = integrate_light_time(sim, ex, t_rel, r_obs, lt0=0.01)
                rhx = float(rho[0]) / rho_mag
                rhy = float(rho[1]) / rho_mag
                rhz = float(rho[2]) / rho_mag

                dot_c = rhx * vx + rhy * vy + rhz * vz
                if dot_c > 1.0:
                    dot_c = 1.0
                elif dot_c < -1.0:
                    dot_c = -1.0
                if math.acos(dot_c) * rad2deg < ang_fov_buffer:
                    out_tuple = _calculate_rates_and_geometry_fast(
                        k,
                        field_ids[idx],
                        mjd_tai,
                        jd_tdb,
                        rho,
                        rho_mag,
                        rhx,
                        rhy,
                        rhz,
                        r_ast,
                        v_ast,
                        r_sun_arr[idx],
                        r_obs,
                        v_sun_arr[idx],
                        v_obs_arr[idx],
                    )
                    rows.append(out_tuple)

    verboselog("Ephemeris generated.")
    if rows:
        ephemeris_df = pd.DataFrame.from_records(rows, columns=column_names)
        for col in column_names[2:]:
            ephemeris_df[col] = ephemeris_df[col].astype(np.float64, copy=False)
    else:
        ephemeris_df = pd.DataFrame(
            {
                col: pd.Series(
                    dtype=(
                        "string"
                        if col == "ObjID"
                        else (pointings_df["FieldID"].dtype if col == "FieldID" else np.float64)
                    )
                )
                for col in column_names
            }
        )

    # if the user has defined an output file name for the ephemeris results, write out to that file
    if ephemeris_csv_filename:
        verboselog("Writing out ephemeris results to file.")
        write_out_ephemeris_file(ephemeris_df, ephemeris_csv_filename, args, sconfigs)

    # join the ephemeris and input orbits dataframe, take special care to make
    # sure the 'ObjID' column types match.
    verboselog("Joining ephemeris to orbits dataframe.")
    ephemeris_df["ObjID"] = ephemeris_df["ObjID"].astype("string")
    orbits_df["ObjID"] = orbits_df["ObjID"].astype("string")
    observations = ephemeris_df.join(orbits_df.set_index("ObjID"), on="ObjID")

    spice.kclear()

    # Return the dataframe needed for Sorcha to continue
    return observations


def get_residual_vectors(v1):
    """
    Decomposes the vector into two unit vectors to facilitate computation of on-sky angles
    The decomposition is such that A  = (-sin (RA), cos(RA), 0) is in the direction of increasing RA,
    and D = (-sin(dec)cos (RA), -sin(dec) sin(RA), cos(dec)) is in the direction of increasing Dec
    The triplet (A,D,v1) forms an orthonormal basis of the 3D vector space.

    Parameters
    ----------
    v1 : array, shape = (3,))
        The vector to be decomposed

    Returns
    -------
    A :  array, shape = (3,))
        A  vector
    D : array, shape = (3,))
        D vector
    """
    x, y, z = v1
    cosd = np.sqrt(1 - z * z)
    A = np.array((-y, x, 0.0)) / cosd
    D = np.array((-z * x / cosd, -z * y / cosd, cosd))
    return A, D


def _calculate_rates_and_geometry_fast(
    obj_id,
    field_id,
    mjd_tai,
    field_jd_tdb,
    rho,
    rho_mag,
    rhx,
    rhy,
    rhz,
    r_ast,
    v_ast,
    r_sun,
    r_obs,
    v_sun,
    v_obs,
):
    """Scalar fast path for calculate_rates_and_geometry avoiding pandas Series lookups and temp arrays."""
    rad2deg = 180.0 / math.pi

    rx, ry, rz = float(rho[0]), float(rho[1]), float(rho[2])
    rax, ray, raz = float(r_ast[0]), float(r_ast[1]), float(r_ast[2])
    vax, vay, vaz = float(v_ast[0]), float(v_ast[1]), float(v_ast[2])
    rsx, rsy, rsz = float(r_sun[0]), float(r_sun[1]), float(r_sun[2])
    rox, roy, roz = float(r_obs[0]), float(r_obs[1]), float(r_obs[2])
    vsx, vsy, vsz = float(v_sun[0]), float(v_sun[1]), float(v_sun[2])
    vox, voy, voz = float(v_obs[0]), float(v_obs[1]), float(v_obs[2])

    ra0 = (rad2deg * math.atan2(rhy, rhx)) % 360
    if rhz > 1.0:
        rhz = 1.0
    elif rhz < -1.0:
        rhz = -1.0
    dec0 = rad2deg * math.asin(rhz)

    drx = vax - vox
    dry = vay - voy
    drz = vaz - voz
    drho_magdt = (1 / rho_mag) * (rx * drx + ry * dry + rz * drz)
    ddeltatdt = drho_magdt / SPEED_OF_LIGHT
    drx = vax * (1 - ddeltatdt) - vox
    dry = vay * (1 - ddeltatdt) - voy
    drz = vaz * (1 - ddeltatdt) - voz

    cosd = math.sqrt(1 - rhz * rhz)
    if cosd == 0.0:
        ax = ay = dx = dy = math.nan
    else:
        ax = -rhy / cosd
        ay = rhx / cosd
        dx = -rhz * rhx / cosd
        dy = -rhz * rhy / cosd
    dz = cosd

    drhx = drx / rho_mag - drho_magdt * rhx / rho_mag
    drhy = dry / rho_mag - drho_magdt * rhy / rho_mag
    drhz = drz / rho_mag - drho_magdt * rhz / rho_mag

    dradt = ax * drhx + ay * drhy
    ddecdt = dx * drhx + dy * drhy + dz * drhz

    rasx = rax - rsx
    rasy = ray - rsy
    rasz = raz - rsz
    vasx = vax - vsx
    vasy = vay - vsy
    vasz = vaz - vsz
    raox = rax - rox
    raoy = ray - roy
    raoz = raz - roz

    dot_phase = (rasx * raox + rasy * raoy + rasz * raoz) / (
        math.sqrt(rasx * rasx + rasy * rasy + rasz * rasz)
        * math.sqrt(raox * raox + raoy * raoy + raoz * raoz)
    )
    if dot_phase > 1.0:
        dot_phase = 1.0
    elif dot_phase < -1.0:
        dot_phase = -1.0
    phase_angle = math.acos(dot_phase)

    obsx = rox - rsx
    obsy = roy - rsy
    obsz = roz - rsz
    dobsx = vox - vsx
    dobsy = voy - vsy
    dobsz = voz - vsz

    return (
        obj_id,
        field_id,
        mjd_tai,
        field_jd_tdb,
        rho_mag * AU_KM,
        drho_magdt * AU_KM / (24 * 60 * 60),
        ra0,
        dradt * 180 / math.pi,
        dec0,
        ddecdt * 180 / math.pi,
        rasx * AU_KM,
        rasy * AU_KM,
        rasz * AU_KM,
        vasx * AU_KM / (24 * 60 * 60),
        vasy * AU_KM / (24 * 60 * 60),
        vasz * AU_KM / (24 * 60 * 60),
        obsx * AU_KM,
        obsy * AU_KM,
        obsz * AU_KM,
        dobsx * AU_KM / (24 * 60 * 60),
        dobsy * AU_KM / (24 * 60 * 60),
        dobsz * AU_KM / (24 * 60 * 60),
        phase_angle * 180 / math.pi,
    )


def calculate_rates_and_geometry(pointing: pd.DataFrame, ephem_geom_params: EphemerisGeometryParameters):
    """Calculate rates and geometry for objects within the field of view

    Parameters
    ----------
    pointing : pandas dataframe
        The dataframe containing the pointing database.
    ephem_geom_params : EphemerisGeometryParameters
        Various parameters necessary to calculate the ephemeris

    Returns
    -------
    : tuple
        Tuple containing the ephemeris parameters needed for Sorcha post processing.
    """
    r_sun = get_vec(pointing, "r_sun")
    r_obs = get_vec(pointing, "r_obs")
    v_sun = get_vec(pointing, "v_sun")
    v_obs = get_vec(pointing, "v_obs")

    ra0, dec0 = vec2ra_dec(ephem_geom_params.rho_hat)
    drhodt = ephem_geom_params.v_ast - v_obs
    drho_magdt = (1 / ephem_geom_params.rho_mag) * np.dot(ephem_geom_params.rho, drhodt)
    ddeltatdt = drho_magdt / (SPEED_OF_LIGHT)
    drhodt = ephem_geom_params.v_ast * (1 - ddeltatdt) - v_obs
    A, D = get_residual_vectors(ephem_geom_params.rho_hat)
    drho_hatdt = (
        drhodt / ephem_geom_params.rho_mag
        - drho_magdt * ephem_geom_params.rho_hat / ephem_geom_params.rho_mag
    )
    dradt = np.dot(A, drho_hatdt)
    ddecdt = np.dot(D, drho_hatdt)
    r_ast_sun = ephem_geom_params.r_ast - r_sun
    v_ast_sun = ephem_geom_params.v_ast - v_sun
    r_ast_obs = ephem_geom_params.r_ast - r_obs
    phase_angle = np.arccos(
        np.dot(r_ast_sun, r_ast_obs) / (np.linalg.norm(r_ast_sun) * np.linalg.norm(r_ast_obs))
    )
    obs_sun = r_obs - r_sun
    dobs_sundt = v_obs - v_sun

    return (
        ephem_geom_params.obj_id,
        pointing["FieldID"],
        ephem_geom_params.mjd_tai,
        pointing["fieldJD_TDB"],
        ephem_geom_params.rho_mag * AU_KM,
        drho_magdt * AU_KM / (24 * 60 * 60),
        ra0,
        dradt * 180 / np.pi,
        dec0,
        ddecdt * 180 / np.pi,
        r_ast_sun[0] * AU_KM,
        r_ast_sun[1] * AU_KM,
        r_ast_sun[2] * AU_KM,
        v_ast_sun[0] * AU_KM / (24 * 60 * 60),
        v_ast_sun[1] * AU_KM / (24 * 60 * 60),
        v_ast_sun[2] * AU_KM / (24 * 60 * 60),
        obs_sun[0] * AU_KM,
        obs_sun[1] * AU_KM,
        obs_sun[2] * AU_KM,
        dobs_sundt[0] * AU_KM / (24 * 60 * 60),
        dobs_sundt[1] * AU_KM / (24 * 60 * 60),
        dobs_sundt[2] * AU_KM / (24 * 60 * 60),
        phase_angle * 180 / np.pi,
    )


def write_out_ephemeris_file(ephemeris_df, ephemeris_csv_filename, args, sconfigs):
    """Writes the ephemeris out to an external file.

    Parameters
    ----------
    ephemeris_df : Pandas DataFrame
        The data frame of ephemeris information to be written out.

    ephemeris_csv_filename : string
        The filepath (without extension) to write the ephemeris file to.

    args: sorchaArguments object or similar
        Command-line arguments from Sorcha.

    sconfigs: dataclass
        Dataclass of configuration file arguments.

    Returns
    -------
    None.
    """

    verboselog = args.pplogger.info if args.loglevel else lambda *a, **k: None

    if sconfigs.input.eph_format == "csv":
        verboselog("Outputting ephemeris to CSV file...")
        PPOutWriteCSV(ephemeris_df, ephemeris_csv_filename + ".csv")
    elif sconfigs.input.eph_format == "whitespace":
        verboselog("Outputting ephemeris to whitespaced CSV file...")
        PPOutWriteCSV(ephemeris_df, ephemeris_csv_filename + ".csv", separator=" ")
    elif sconfigs.input.eph_format == "hdf5" or sconfigs.output.output_format == "h5":
        verboselog("Outputting ephemeris to HDF5 binary file...")
        PPOutWriteHDF5(ephemeris_df, ephemeris_csv_filename + ".h5", "sorcha_ephemeris")
