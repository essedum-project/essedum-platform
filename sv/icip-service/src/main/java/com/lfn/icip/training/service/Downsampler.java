package com.lfn.icip.training.service;

import java.util.ArrayList;
import java.util.List;

import com.lfn.icip.training.dto.TrainingDtos.MetricPoint;

/** Largest-Triangle-Three-Buckets down-sampling for chart reads. Raw rows are never modified. */
final class Downsampler {

	static final int MAX_POINTS = 5000;

	private Downsampler() {
	}

	static List<MetricPoint> lttb(List<MetricPoint> data, int threshold) {
		int n = data.size();
		if (threshold < 3 || n <= threshold) {
			return data;
		}
		List<MetricPoint> out = new ArrayList<>(threshold);
		out.add(data.get(0));
		double bucket = (double) (n - 2) / (threshold - 2);
		int a = 0;
		for (int i = 0; i < threshold - 2; i++) {
			int avgStart = (int) Math.floor((i + 1) * bucket) + 1;
			int avgEnd = Math.min((int) Math.floor((i + 2) * bucket) + 1, n);
			double avgX = 0;
			double avgY = 0;
			int len = Math.max(avgEnd - avgStart, 1);
			for (int j = avgStart; j < avgStart + len && j < n; j++) {
				avgX += x(data.get(j));
				avgY += y(data.get(j));
			}
			avgX /= len;
			avgY /= len;
			int rangeStart = (int) Math.floor(i * bucket) + 1;
			int rangeEnd = Math.min((int) Math.floor((i + 1) * bucket) + 1, n);
			double ax = x(data.get(a));
			double ay = y(data.get(a));
			double maxArea = -1;
			int next = rangeStart;
			for (int j = rangeStart; j < rangeEnd; j++) {
				double area = Math.abs((ax - avgX) * (y(data.get(j)) - ay) - (ax - x(data.get(j))) * (avgY - ay)) * 0.5;
				if (area > maxArea) {
					maxArea = area;
					next = j;
				}
			}
			out.add(data.get(next));
			a = next;
		}
		out.add(data.get(n - 1));
		return out;
	}

	private static double x(MetricPoint p) {
		return p.step() == null ? 0 : p.step();
	}

	private static double y(MetricPoint p) {
		return p.value() == null ? 0 : p.value();
	}
}
