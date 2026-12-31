# Developed for the Vera C. Rubin Observatory/LSST Data Management System.
# This product includes software developed by the
# Vera C. Rubin Observatory/LSST Project (https://www.lsst.org).
#
# Copyright 2020 University of Washington
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import logging
import math
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import sys
import importlib_resources

from numba import njit

deg2rad = np.radians
sin = np.sin
cos = np.cos

logger = logging.getLogger(__name__)


@njit(cache=True)
def _apply_footprint_numba(
    ra_deg,
    dec_deg,
    field_ra_deg,
    field_dec_deg,
    field_rot_deg,
    has_rot,
    corners_x,
    corners_y,
    corner_offsets,
    centers_x,
    centers_y,
    r2_arr,
    true_areas,
    cell_offsets,
    cell_dets,
    xmin,
    xmax,
    ymin,
    ymax,
    inv_dx,
    inv_dy,
    nx,
    ny,
    eps,
    use_edge_thresh,
    edge_thresh_rad,
):
    n_pts = ra_deg.shape[0]
    n_det = centers_x.shape[0]
    hit_det = np.full(n_pts, -1, dtype=np.int32)
    counts = np.zeros(n_det, dtype=np.int64)
    has_overlap = False
    deg2rad_c = math.pi / 180.0

    for i in range(n_pts):
        ra_i = ra_deg[i] * deg2rad_c
        dec_i = dec_deg[i] * deg2rad_c
        cra = math.cos(ra_i)
        sra = math.sin(ra_i)
        cdec = math.cos(dec_i)
        sdec = math.sin(dec_i)
        ox = cra * cdec
        oy = sra * cdec
        oz = sdec

        fra_i = field_ra_deg[i] * deg2rad_c
        fdec_i = field_dec_deg[i] * deg2rad_c
        cfra = math.cos(fra_i)
        sfra = math.sin(fra_i)
        cfdec = math.cos(fdec_i)
        sfdec = math.sin(fdec_i)
        fx = cfra * cfdec
        fy = sfra * cfdec
        fz = sfdec

        fnx = math.sqrt(fy * fy + fx * fx)
        if fnx == 0.0:
            continue
        fxx = -fy / fnx
        fxy = fx / fnx

        fyx = -fz * fxy
        fyy = fz * fxx
        fyz = fx * fxy - fy * fxx
        fny = math.sqrt(fyx * fyx + fyy * fyy + fyz * fyz)
        if fny == 0.0:
            continue
        fyx /= fny
        fyy /= fny
        fyz /= fny

        denom = fx * ox + fy * oy + fz * oz
        if denom == 0.0:
            continue
        k = 1.0 / denom
        dx_o = ox * k - fx
        dy_o = oy * k - fy
        dz_o = oz * k - fz

        tx = dx_o * fxx + dy_o * fxy
        ty = dx_o * fyx + dy_o * fyy + dz_o * fyz

        if has_rot:
            rot_i = field_rot_deg[i] * deg2rad_c
            crot = math.cos(rot_i)
            srot = math.sin(rot_i)
            px = tx * crot - ty * srot
            py = tx * srot + ty * crot
        else:
            px = tx
            py = ty

        if not (xmin <= px < xmax and ymin <= py < ymax):
            continue
        ix = int((px - xmin) * inv_dx)
        iy = int((py - ymin) * inv_dy)
        if ix < 0 or ix >= nx or iy < 0 or iy >= ny:
            continue

        cell = iy * nx + ix
        cs = cell_offsets[cell]
        ce = cell_offsets[cell + 1]

        for c_idx in range(cs, ce):
            d = cell_dets[c_idx]
            ddx = px - centers_x[d]
            ddy = py - centers_y[d]
            if ddx * ddx + ddy * ddy > r2_arr[d]:
                continue

            c0 = corner_offsets[d]
            c1 = corner_offsets[d + 1]
            area_sum = 0.0
            prev_x = corners_x[c1 - 1] - px
            prev_y = corners_y[c1 - 1] - py
            for c in range(c0, c1):
                cur_x = corners_x[c] - px
                cur_y = corners_y[c] - py
                area_sum += abs(cur_x * prev_y - cur_y * prev_x)
                prev_x = cur_x
                prev_y = cur_y

            if abs(0.5 * area_sum - true_areas[d]) > eps:
                continue

            if use_edge_thresh:
                too_close = False
                for c in range(c0, c1):
                    cn = c + 1 if c + 1 < c1 else c0
                    x0 = corners_x[c]
                    y0 = corners_y[c]
                    x1 = corners_x[cn]
                    y1 = corners_y[cn]
                    ex = x1 - x0
                    ey = y1 - y0
                    len_sq = ex * ex + ey * ey
                    if len_sq == 0.0:
                        dist = math.sqrt((px - x0) * (px - x0) + (py - y0) * (py - y0))
                    else:
                        t = ((px - x0) * ex + (py - y0) * ey) / len_sq
                        if t < 0.0:
                            t = 0.0
                        elif t > 1.0:
                            t = 1.0
                        proj_x = x0 + ex * t
                        proj_y = y0 + ey * t
                        dist = math.sqrt((px - proj_x) * (px - proj_x) + (py - proj_y) * (py - proj_y))
                    if not (dist > edge_thresh_rad):
                        too_close = True
                        break
                if too_close:
                    continue

            if hit_det[i] != -1:
                has_overlap = True
                break
            hit_det[i] = d
            counts[d] += 1

        if has_overlap:
            break

    if has_overlap:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64), True

    # Counting-sort by detector index to preserve exact (detector_idx, point_idx) ordering
    offsets = np.empty(n_det, dtype=np.int64)
    total = 0
    for d in range(n_det):
        offsets[d] = total
        total += counts[d]

    out_detected = np.empty(total, dtype=np.int64)
    out_det_id = np.empty(total, dtype=np.int64)
    for i in range(n_pts):
        d = hit_det[i]
        if d != -1:
            pos = offsets[d]
            out_detected[pos] = i
            out_det_id[pos] = d
            offsets[d] = pos + 1

    return out_detected, out_det_id, False


def distToSegment(points, x0, y0, x1, y1):
    """Compute the distance from each point to the line segment defined by
    the points (x0, y0) and (x1, y1).  Returns the distance in the same
    units as the points are specified in (radians, degrees, etc.). Uses planar
    geometry for the calculations (assuming small angular distances).

    Parameters
    -----------
    points : array
        Array of shape (2, n) describing the corners of the sensor.

    x0 : float
        The x coordinate of the first end of the segment.

    y0 : float
        The y coordinate of the first end of the segment.

    x1 : float
        The x coordinate of the second end of the segment.

    y1 : float
        The y coordinate of the second end of the segment.

    Returns
    --------
    dist : array
        Array of length n storing the distances.
    """
    # Handle the case where the segment is a point: (x0 == x1) and (y0 == y1)
    len_sq = (x1 - x0) * (x1 - x0) + (y1 - y0) * (y1 - y0)
    if len_sq == 0.0:
        return np.sqrt((points[0] - x0) * (points[0] - x0) + (points[1] - y0) * (points[1] - y0))

    # Find the closest point on the line segment.
    t = ((points[0] - x0) * (x1 - x0) + (points[1] - y0) * (y1 - y0)) / len_sq
    t[t < 0.0] = 0.0
    t[t > 1.0] = 1.0
    proj_x = x0 + (x1 - x0) * t
    proj_y = y0 + (y1 - y0) * t

    # Compute the distances to the closest points on the line segment.
    return np.sqrt((points[0] - proj_x) * (points[0] - proj_x) + (points[1] - proj_y) * (points[1] - proj_y))


# ==============================================================================
# coordinate transforms
# ==============================================================================


def radec_to_tangent_plane(ra, dec, field_ra, field_dec):
    """
    Converts ra and dec to xy on the plane tangent to image center, in the 2-d coordinate system where y is aligned with the meridian.

    Parameters
    -----------
    ra: float/array of floats
         observation Right Ascension, radians.

    dec : float/array of floats
         observation Declination, radians.

    field_ra : float/array of floats
         field pointing Right Ascension, radians.

    field_dec : float/array of floats
         field pointing Declination, radians.


    Returns
    ----------
    x, y : float/array of floats
        Coordinates on the focal plane, radians projected  to the plane tangent to the unit sphere.

    """

    # convert to cartesian coordiantes on unit sphere
    observation_vectors = np.array([cos(ra) * np.cos(dec), sin(ra) * np.cos(dec), sin(dec)])  # x  # y  # z

    field_vectors = np.array(
        [cos(field_ra) * np.cos(field_dec), sin(field_ra) * np.cos(field_dec), sin(field_dec)]
    )

    # make the basis vectors for the fields of view
    # the "x" basis is easy, 90 d rotation of the x, y components
    focalx = np.zeros(field_vectors.shape)
    focalx[0] = -field_vectors[1]
    focalx[1] = field_vectors[0]

    # "y" by taking cross product of field vector and "x"
    focaly = np.cross(field_vectors, focalx, axis=0)

    # normalize
    focalx /= np.linalg.norm(focalx, axis=0)
    focaly /= np.linalg.norm(focaly, axis=0)

    # extend observation vectors to plane tangent to field pointings
    k = 1.0 / np.sum(field_vectors * observation_vectors, axis=0)
    observation_vectors *= k
    observation_vectors -= field_vectors

    # get observation vectors as combinations of focal vectors
    x = np.sum(observation_vectors * focalx, axis=0)
    y = np.sum(observation_vectors * focaly, axis=0)

    return x, y


def radec_to_focal_plane(ra, dec, field_ra, field_dec, field_rot):
    """
    Convert ra, dec to points on focal plane, x pointing to celestial north

    Parameters
    -----------
    ra: float/array of floats
          observation Right Ascension, radians.

    dec : float/array of floats
          observation Declination, radians.

    field_ra : float/array of floats
          field pointing Right Ascension, radians.

    field_dec : float/array of floats
          field pointing Declination, radians.

    field_roat : float/array of floats
          field rotation angle, radians

    Returns
    ----------
     x, y : float/array of floats
         Coordinates on the focal plane, radians on the detector focal plane

    """

    x, y = radec_to_tangent_plane(ra, dec, field_ra, field_dec)
    # rotate focal plane to align with detectors
    xy = x + 1.0j * y
    xy *= np.exp(1.0j * field_rot)  # which direction to rotate?

    x = np.real(xy)
    y = np.imag(xy)

    return x, y


# ==============================================================================
# detector class
# ==============================================================================


class Detector:
    """Detector class"""

    def __init__(self, points, ID=0, units="radians"):
        """
        Initiates a detector object.

        Parameters
        -----------
        points : array
            Array of shape (2, n) describing the corners of the sensor.

        ID : int, optional
            Aan integer ID for the sensor. Default =0.

        units : string, optional
            Units that points is provided in, "radians" or "degrees" from
            center of the focal plane. Default = "radians"

        Returns
        ----------
        detector : Detector
            A Detector object instance.

        """

        # points  --->   should be shape dims, n points
        self.ID = ID
        self.ra = points[0]
        self.dec = points[1]
        self.units = units

        if units == "degrees" or units == "deg":
            self.deg2rad()

        # generate focal plane coordinates
        # convert to xyz on unit sphere
        z = np.cos(self.ra) * np.cos(self.dec)  # x
        self.x = sin(self.ra) * np.cos(self.dec)  # y
        self.y = sin(self.dec)

        # project to focal plane
        self.x /= z
        self.y /= z

        # calculate centroid
        self.centerx = np.sum(self.x) / len(self.x)
        self.centery = np.sum(self.y) / len(self.y)

    def ison(self, point, ϵ=10.0 ** (-11), edge_thresh=None, plot=False):
        """
        Determines whether a point (or array of points) falls on the
        detector.

        Parameters
        -----------
        point : array
            Array of shape (2, n) for n points.

        ϵ : float, default: 10.0 ** (-11)
            Threshold for whether point is on detector.

        edge_thresh: float, default=None
            The focal plane distance (in arcseconds) from the detector's edge
            for a point to be counted. Removes points that are too
            close to the edge for source detection.

        plot : Boolean, default=False
            Flag for whether to plot the detector and the point.

        Returns
        ----------
        selectedidx : array
            Indices of points in point array that fall on the sensor.
        """
        # points needs to be shape 2,n
        # if single point, needs to be an array of single element arrays
        if len(point.shape) != 2 or point.shape[0] != 2:
            logger.error(f"ERROR: Detector.ison invalid array {point.shape}")
            sys.exit(f"ERROR: Detector.ison invalid array {point.shape}")

        # check whether point is in circle bounding the detector
        r2 = np.max((self.x - self.centerx) ** 2 + (self.y - self.centery) ** 2)
        selectedidx = np.where((point[0] - self.centerx) ** 2 + (point[1] - self.centery) ** 2 <= r2)[0]

        # check whether selected fall on the detector
        # compare true area to the segmented area
        selectedidx = selectedidx[np.abs(self.segmentedArea(point[:, selectedidx]) - self.trueArea()) <= ϵ]

        # If there is a threshold to the edge, further filter selectedidx.
        if edge_thresh is not None and len(selectedidx) > 0:
            # Convert edge threshold to the same units as the detector.
            if self.units == "degrees" or self.units == "deg":
                edge_thresh = edge_thresh / 3600.0
            elif self.units == "radians" or self.units == "rad":
                edge_thresh = np.radians(edge_thresh / 3600.0)
            else:
                logger.error(f"ERROR: Detector.ison unable to convert edge_thresh to {self.units}")
                sys.exit(f"ERROR: Detector.ison unable to convert edge_thresh to {self.units}")

            n = len(self.x)
            for i in range(n):  # test each edge
                dist_to_edge = distToSegment(
                    point[:, selectedidx],
                    self.x[i],
                    self.y[i],
                    self.x[(i + 1) % n],
                    self.y[(i + 1) % n],
                )
                selectedidx = selectedidx[dist_to_edge > edge_thresh]

        if plot:
            x = point[0][selectedidx]
            y = point[1][selectedidx]

            plt.scatter(x, y, color="red", s=3.0)

        return selectedidx

    def trueArea(self):
        """
        Returns the area of the detector. Uses the same method as
        segmentedArea, but the test point is the mean of the corner coordinates.
        Will probably fail if the sensor is not convex.

        Parameters
        -----------
        None.

        Returns
        ----------
        area : float
            The area of the detector.

        """
        x = self.x - self.centerx
        y = self.y - self.centery

        xrolled = np.roll(x, 1)
        yrolled = np.roll(y, 1)

        area = 0.5 * np.sum(np.abs(x * yrolled - y * xrolled))

        return area

    def segmentedArea(self, point):
        """
        Returns the area of the detector by calculating the area of each
        triangle segment defined by each pair of adjacent corners and a point
        inside the sensor.
        Fails if the point is not inside the sensor or if the sensor is not
        convex.

        Parameters
        -----------
        point : array
            Array of shape (2, n) for n points.

        Returns
        ----------
        area : float
            The area of the detector.
        """

        # so that both a single and many points work
        ncorners = self.x.shape[0]

        if len(point.shape) == 1:
            x = self.x - point[0]
            y = self.y - point[1]

        else:
            x = (np.zeros((ncorners, point.shape[1])).T + self.x).T - point[0]
            y = (np.zeros((ncorners, point.shape[1])).T + self.y).T - point[
                1
            ]  # copy over an array to make broadcasting work

        xrolled = np.roll(x, 1, axis=0)
        yrolled = np.roll(y, 1, axis=0)
        area = []

        for i in range(len(self.x)):
            area.append(np.abs(x[i] * yrolled[i] - y[i] * xrolled[i]))

        return 0.5 * (np.sum(area, axis=0))

    def sortCorners(self):
        """
        Sorts the corners to be counterclockwise by angle from center of
        the detector. Modifies self.

        Parameters
        -----------
        None.

        Returns
        ----------
        None.

        """

        # convert corners to angles (radians)
        theta = np.arctan2(self.y - self.centery, self.x - self.centerx)

        neworder = np.argsort(theta)
        self.x = self.x[neworder]
        self.y = self.y[neworder]

    def rotateDetector(self, theta):
        """
        Rotates a sensor around the origin of the coordinate system its
        corner locations are provided in.

        Parameters
        -----------
        theta : float
            Angle to rotate by, in radians.

        Returns
        ----------
        Detector:  Detector
            New Detector instance.

        """

        # convert rotation angle to complex number
        q = cos(theta) + sin(theta) * 1.0j

        # convert points to complex numbers
        coords = self.x + self.y * 1.0j

        # rotate
        newcoords = coords * q
        return Detector(np.array((np.real(newcoords), np.imag(newcoords))), self.ID)

    def rad2deg(self):
        """
        Converts corners from radians to degrees.

        Parameters
        -----------
        None.

        Returns
        ----------
        None.

        """

        if self.units == "radians":
            self.x = np.degrees(self.x)
            self.y = np.degrees(self.y)
            self.centerx = np.degrees(self.centerx)
            self.centery = np.degrees(self.centery)
            self.units = "degrees"
        else:
            print("Units are already degrees")

    def deg2rad(self):
        """
        Converts corners from degrees to radians.

        Parameters
        -----------
        None.

        Returns
        ----------
        None.

        """

        if self.units == "degrees":
            self.x = np.radians(self.x)
            self.y = np.radians(self.y)
            self.centerx = np.radians(self.centerx)
            self.centery = np.radians(self.centery)
            self.units = "radians"
        else:
            print("Units are already radians")

    def plot(self, theta=0.0, color="gray", units="rad", annotate=False):
        """
        Plots the footprint for an individual sensor. Currently not on the
        focal plane, just the sky coordinates. Relatively minor difference
        (width of footprint for LSST is <2.1 degrees), so should be fine for
        internal demonstration purposes, but not for confirming algorithms or
        for offical plots.

        Parameters
        -----------
        theta : float, optional
            Aangle to rotate footprint by, radians or degrees. Default =0.0

        color :string, optional
            Line color. Default = "gray"

        units: string, optional
            Units. Units is provided in ("deg" or "rad"). Default = 'rad'.

        annotate : Boolean
            Flag whether to annotate each sensor with its index in self.detectors.
            Default = False

        Returns
        ----------
        None.

        """

        detector = self.rotateDetector(theta)
        if units == "deg":
            detector.rad2deg()
        nd = len(self.x)
        x = np.zeros(nd + 1)
        x[0:nd] = detector.x
        x[-1] = x[0]
        y = np.zeros(nd + 1)
        y[0:nd] = detector.y
        y[-1] = y[0]
        plt.plot(x, y, color=color)

        if annotate is True:
            plt.annotate(str(detector.ID), (detector.centerx, detector.centery))


# ==============================================================================
# camera class
# ==============================================================================


class Footprint:
    """Camera footprint class"""

    def __init__(self, path=None, surveyname="rubin_sim", detectorName="detector"):
        """
        Initiates a Footprint object.

        Parameters
        -----------
        path : string, default = None
            Path to a .csv file containing detector corners.

        detectorName : string, default="detector
            Name of column in detector file indicating to which sensor a
            corner belongs.

        Returns
        ----------
        Footprint : Footprint
            Footprint object for the provided sensors.

        """

        # file should be a .csv (and should be actually comma seperated)
        # the center of the camera should be the origin
        # if the user doesn't provide their own version of the footprint,
        # we'll use the default LSST version that comes included.
        if path:
            try:
                allcornersdf = pd.read_csv(path)
                logger.info(f"Using CCD Detector file: {path}")
            except IOError:
                logger.error(f"Provided detector footprint file does not exist.")
                sys.exit(1)

        else:
            try:
                if surveyname.lower() in ["rubin_sim", "lsst"]:
                    default_camera_config_file = "data/LSST_detector_corners_100123.csv"
                if surveyname.lower() == "des":
                    default_camera_config_file = "data/DES_ccd_corners.csv"
                # stream = pkg_resources.resource_stream(__name__, default_camera_config_file)
                # stream = importlib_resources.as_file( default_camera_config_file )
                stream = importlib_resources.files(__name__).joinpath(default_camera_config_file)
                logger.info(f"Using built-in CCD Detector file: {default_camera_config_file}")
                allcornersdf = pd.read_csv(stream)
            except IOError:
                logger.error(f"Error loading default camera footprint, exiting ...")
                sys.exit(1)

        # build dictionary of detectorName:[list_of_inds]
        det_to_inds = {}
        for det in allcornersdf.detector.unique():
            det_to_inds[det] = allcornersdf.index[allcornersdf.detector == det].tolist()

        # create a list of `Detector` objects using the list_of_inds for each detector
        self.detectors = [
            Detector(
                np.array(
                    (
                        allcornersdf.iloc[inds].x,
                        allcornersdf.iloc[inds].y,
                    )
                ),
                det,
            )
            for det, inds in det_to_inds.items()
        ]

        self.N = len(self.detectors)

        # sort the corners of each detector
        for i in range(self.N):
            self.detectors[i].sortCorners()

        self._packed_grid = None

    def _detector_signature(self):
        return tuple((id(d), d.units, float(d.centerx), float(d.centery)) for d in self.detectors)

    def _build_packed_grid(self, sig, nx=32, ny=32):
        """Precompute contiguous detector geometry and a 2D spatial grid for fast lookup."""
        n_det = len(self.detectors)
        if n_det == 0:
            return None
        for det in self.detectors:
            if det.units not in ("radians", "rad"):
                return None

        corner_offsets = np.empty(n_det + 1, dtype=np.int32)
        corner_offsets[0] = 0
        for i, det in enumerate(self.detectors):
            corner_offsets[i + 1] = corner_offsets[i] + len(det.x)

        total_corners = int(corner_offsets[-1])
        corners_x = np.empty(total_corners, dtype=np.float64)
        corners_y = np.empty(total_corners, dtype=np.float64)
        centers_x = np.empty(n_det, dtype=np.float64)
        centers_y = np.empty(n_det, dtype=np.float64)
        r2_arr = np.empty(n_det, dtype=np.float64)
        true_areas = np.empty(n_det, dtype=np.float64)

        xmin = math.inf
        xmax = -math.inf
        ymin = math.inf
        ymax = -math.inf

        for i, det in enumerate(self.detectors):
            c0 = corner_offsets[i]
            c1 = corner_offsets[i + 1]
            corners_x[c0:c1] = det.x
            corners_y[c0:c1] = det.y
            cx = float(det.centerx)
            cy = float(det.centery)
            centers_x[i] = cx
            centers_y[i] = cy
            r2 = float(np.max((det.x - cx) ** 2 + (det.y - cy) ** 2))
            r2_arr[i] = r2
            true_areas[i] = float(det.trueArea())
            r = math.sqrt(r2)
            if cx - r < xmin:
                xmin = cx - r
            if cx + r > xmax:
                xmax = cx + r
            if cy - r < ymin:
                ymin = cy - r
            if cy + r > ymax:
                ymax = cy + r

        pad = 1e-9
        xmin -= pad
        xmax += pad
        ymin -= pad
        ymax += pad
        inv_dx = nx / (xmax - xmin)
        inv_dy = ny / (ymax - ymin)

        cells = [[] for _ in range(nx * ny)]
        for i in range(n_det):
            r = math.sqrt(r2_arr[i])
            ix0 = max(0, int((centers_x[i] - r - xmin) * inv_dx))
            ix1 = min(nx - 1, int((centers_x[i] + r - xmin) * inv_dx))
            iy0 = max(0, int((centers_y[i] - r - ymin) * inv_dy))
            iy1 = min(ny - 1, int((centers_y[i] + r - ymin) * inv_dy))
            for iy in range(iy0, iy1 + 1):
                row_off = iy * nx
                for ix in range(ix0, ix1 + 1):
                    cells[row_off + ix].append(i)

        cell_offsets = np.empty(nx * ny + 1, dtype=np.int32)
        cell_offsets[0] = 0
        for c_i, c_list in enumerate(cells):
            cell_offsets[c_i + 1] = cell_offsets[c_i] + len(c_list)
        cell_dets = np.empty(int(cell_offsets[-1]), dtype=np.int32)
        pos = 0
        for c_list in cells:
            for d in c_list:
                cell_dets[pos] = d
                pos += 1

        return (
            sig,
            corners_x,
            corners_y,
            corner_offsets,
            centers_x,
            centers_y,
            r2_arr,
            true_areas,
            cell_offsets,
            cell_dets,
            xmin,
            xmax,
            ymin,
            ymax,
            inv_dx,
            inv_dy,
            nx,
            ny,
        )

    def plot(self, theta=0.0, color="gray", units="rad", annotate=False):
        """
        Plots the footprint. Currently not on the focal plane, just the sky
        coordinates. Relatively minor difference (width of footprint for LSST
        is <2.1 degrees), so should be fine for internal demonstration
        purposes, but not for confirming algorithms or for offical plots.

        Parameters
        -----------
        theta : float, default=0.0
            Angle to rotate footprint by, radians or degrees.

        color : string, default="gray"
            Line color.

        units : string, default="rad"
            Units theta is provided in ("deg" or "rad").

        annotate : boolean, default=False
            Whether to annotate each sensor with its index in
            self.detectors.

        Returns
        ----------
        None.

        """

        for i in range(self.N):
            self.detectors[i].plot(theta=theta, color=color, units=units, annotate=annotate)

    def applyFootprint(
        self,
        field_df,
        ra_name="RA_deg",
        dec_name="Dec_deg",
        field_name="FieldID",
        ra_name_field="fieldRA_deg",
        dec_name_field="fieldDec_deg",
        rot_name_field="fieldRotSkyPos_deg",
        edge_thresh=None,
    ):
        """
        Determine whether detections fall on the sensors defined by the
        footprint. Also returns the an ID for the sensor a detection is made
        on.

        Parameters
        -----------
        field_df : Pandas dataframe
            Dataframe containing detection information with pointings.

        ra_name : string, default = "RA_deg"
            "field_df" dataframe's column name for object's RA
             for the given observation. [units: degrees]

        dec_name : string, optional, default = "Dec_deg"
            "field_df" dataframe's column name for object's declination
             for the given observation.  [units: dgrees]

        ra_name_field : string, default = "fieldRA_deg"
            "field_df" dataframe's column name for the observation field's RA
             [units: degrees]

        dec_name_field : string, default = "fieldDec_deg"
            "field_df" dataframe's column name for the observation field's declination
            [Units: degrees]

        rot_name_field: string, default = "fieldRotSkyPos_deg"
            "field_df" dataframe's column name for the observation field's rotation angle
            Default = "fieldRotSkyPos_deg" [Units: degrees]

        edge_thresh: float, default=None
            An angular threshold in arcseconds for dropping pixels too close to the edge.

        Returns
        ----------
        detected : array
            Indices of rows in field_df which fall on the sensor(s).

        detectorID : array
            Index corresponding to a detector in self.detectors for each entry in detected.

        """

        ra_deg = np.asarray(field_df[ra_name], dtype=np.float64)
        dec_deg = np.asarray(field_df[dec_name], dtype=np.float64)
        fieldra_deg = np.asarray(field_df[ra_name_field], dtype=np.float64)
        fielddec_deg = np.asarray(field_df[dec_name_field], dtype=np.float64)

        has_rot = rot_name_field in field_df
        if has_rot:
            rot_deg = np.asarray(field_df[rot_name_field], dtype=np.float64)
        else:
            rot_deg = np.empty(0, dtype=np.float64)

        sig = self._detector_signature()
        if self._packed_grid is None or self._packed_grid[0] != sig:
            self._packed_grid = self._build_packed_grid(sig)

        if self._packed_grid is not None:
            (
                _,
                corners_x,
                corners_y,
                corner_offsets,
                centers_x,
                centers_y,
                r2_arr,
                true_areas,
                cell_offsets,
                cell_dets,
                xmin,
                xmax,
                ymin,
                ymax,
                inv_dx,
                inv_dy,
                nx,
                ny,
            ) = self._packed_grid
            use_edge_thresh = edge_thresh is not None
            edge_thresh_rad = np.radians(edge_thresh / 3600.0) if use_edge_thresh else 0.0
            detected_arr, det_id_arr, has_overlap = _apply_footprint_numba(
                ra_deg,
                dec_deg,
                fieldra_deg,
                fielddec_deg,
                rot_deg,
                has_rot,
                corners_x,
                corners_y,
                corner_offsets,
                centers_x,
                centers_y,
                r2_arr,
                true_areas,
                cell_offsets,
                cell_dets,
                xmin,
                xmax,
                ymin,
                ymax,
                inv_dx,
                inv_dy,
                nx,
                ny,
                1e-11,
                use_edge_thresh,
                edge_thresh_rad,
            )
            if not has_overlap:
                return detected_arr, det_id_arr

        # Fallback for overlapping or non-radian detectors
        ra = np.deg2rad(ra_deg)
        dec = np.deg2rad(dec_deg)
        fieldra = np.deg2rad(fieldra_deg)
        fielddec = np.deg2rad(fielddec_deg)
        rotSkyPos = np.deg2rad(rot_deg) if has_rot else np.zeros(len(field_df), dtype=np.float64)
        points = np.array((radec_to_focal_plane(ra, dec, fieldra, fielddec, rotSkyPos)))

        # check whether they land on any of the detectors
        detected = []
        detectorId = []
        i = 0
        for detector in self.detectors:
            stuff = detector.ison(points, edge_thresh=edge_thresh)
            detected.append(stuff)
            detectorId.append([i] * len(stuff))
            i += 1

        return np.concatenate(detected), np.concatenate(detectorId)
