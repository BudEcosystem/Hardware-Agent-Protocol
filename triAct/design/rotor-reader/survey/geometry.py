"""Dimensioned specimen-camera field, independent gauge fits and conservative acquired footprints.

Distances are millimeters. Pixel rectangles use their outer bounds; pixel (0,0) is
a center and the first active edge is -0.5. All point coordinates are x then y.
No control endpoint, board, or camera is opened here.
"""
from dataclasses import dataclass
import math
import numpy as np


def finite(v, shape=None):
    a=np.asarray(v,dtype=float)
    if not np.isfinite(a).all() or (shape and a.shape!=shape):
        raise ValueError('Supply finite coordinates of the required shape')
    return a


@dataclass(frozen=True)
class CameraMode:
    sensor_px:tuple
    native_pitch_um:float
    crop_xywh:tuple
    combine:int
    objective:float
    relay:float

    def dimensions(self):
        sensor=finite(self.sensor_px,(2,));roi=finite(self.crop_xywh,(4,))
        p=float(self.native_pitch_um);mag=float(self.objective)*float(self.relay)
        if not math.isfinite(p*mag) or min(p,mag)<=0 or type(self.combine) is not int or self.combine<1:
            raise ValueError('Camera and objective dimensions must be positive')
        if np.any(sensor<1) or np.any(sensor!=np.round(sensor)) or np.any(roi!=np.round(roi)) or np.any(roi[:2]<0) or np.any(roi[2:]<=0) or np.any(roi[:2]+roi[2:]>sensor) or np.any(roi[2:]%self.combine):
            raise ValueError('The acquired native ROI must fit the physical sensor at the registered integer combination')
        return dict(output_px=(roi[2:]/self.combine).astype(int).tolist(),specimen_um_per_output_pixel=p*self.combine/mag,field_mm=(roi[2:]*p/(1000*mag)).tolist(),effective_magnification=mag)


def fit_affine(train, heldout):
    """Fit independently directed gauge→image and carriage→image transforms.

    Rows are [gauge_X_mm,gauge_Y_mm,carriage_X_mm,carriage_Y_mm,u_px,v_px].
    Capture a traceable asymmetric grid at independently measured 2-axis poses.
    This numerical fit neither assigns certified bounds nor authenticates a frame.
    """
    def unpack(rows):
        q=finite(rows)
        if q.ndim!=2 or q.shape[1]!=6 or len(q)<6:raise ValueError('Two-dimensional gauge correspondences and separate held-out poses are required')
        return q[:,:4],q[:,4:]
    x,y=unpack(train);xh,yh=unpack(heldout)
    if len(set(map(tuple,np.round(x[:,2:4],9)))&set(map(tuple,np.round(xh[:,2:4],9)))):raise ValueError('Holdout requires completely unseen stage positions')
    base=x.mean(0);scale=x.std(0)
    if np.any(scale<1e-7):raise ValueError('Gauge and stage need independent moves on both axes')
    a=np.c_[(x-base)/scale,np.ones(len(x))]
    if np.linalg.matrix_rank(a)<5 or np.linalg.cond(a)>50:raise ValueError('The calibration did not separate gauge geometry from stage movement')
    beta=np.linalg.lstsq(a,y,rcond=None)[0];mat=(beta[:4]/scale[:,None]).T;origin=beta[4]-mat@base
    if any(np.linalg.cond(m)>8 for m in (mat[:,:2],mat[:,2:])):raise ValueError('A projection is degenerate')
    # Require a 2-D holdout that tests translation and specimen positions separately.
    hc=xh-xh.mean(0)
    if any(np.linalg.matrix_rank(hc[:,i:i+2],tol=1e-9)<2 for i in (0,2)):raise ValueError('Holdout must span both gauge and both carriage axes')
    errors=lambda xx,yy:np.linalg.norm(xx@mat.T+origin-yy,axis=1)
    return dict(gauge_px_per_mm=mat[:,:2].tolist(),stage_px_per_mm=mat[:,2:].tolist(),origin_px=origin.tolist(),train_max_error_px=float(errors(x,y).max()),holdout_max_error_px=float(errors(xh,yh).max()),holdout_rms_px=float(np.sqrt(np.mean(errors(xh,yh)**2))),gauge_specimen_um_per_image_x_y=(np.linalg.norm(np.linalg.inv(mat[:,:2]),axis=0)*1000).tolist())


def overlap(shape, stage_px_per_mm, first_xy, second_xy, radial_error_mm, *, registration_residual_px, matrix_row_error_px_per_mm):
    """Certified lower extent under supplied bounds, along the image's two axes.

    The two exposure positions have independent radial bounds; charge both.
    A fitted row error is an operator-norm bound. A separate calibrated edge
    allowance is charged at both exposures. Acquisition stationarity, transport
    identity and mechanical custody must have been established by the caller.
    """
    wh=finite(shape,(2,));a=finite(stage_px_per_mm,(2,2));dx=finite(second_xy,(2,))-finite(first_xy,(2,));e=finite(radial_error_mm,(2,))
    re=finite(registration_residual_px,(2,));me=finite(matrix_row_error_px_per_mm,(2,))
    if (wh<=0).any() or min(np.min(e),np.min(re),np.min(me))<0 or np.linalg.cond(a)>8:raise ValueError('Unusable calibration, position uncertainty or frame shape')
    delta=a@dx;err=(np.linalg.norm(a,axis=1)+me)*e.sum()+me*np.linalg.norm(dx)+2*re
    length=np.maximum(0,wh-np.abs(delta)-err)
    return dict(displacement_px=delta.tolist(),two_read_margin_px=err.tolist(),guaranteed_overlap_xy_px=length.tolist(),guaranteed_axis_fractions=(length/wh).tolist(),guaranteed_area_fraction=float(np.prod(length/wh)))


def required_native_crop(field_mm, pitch_um, objective, relay):
    v=finite(field_mm,(2,));scale=objective*relay*1000/pitch_um
    if not math.isfinite(scale) or scale<=0 or np.any(v<=0):raise ValueError('Invalid camera projection')
    return (v*scale).tolist()
